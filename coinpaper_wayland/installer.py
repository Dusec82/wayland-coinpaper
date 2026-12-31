"""User-level installation of a verified standalone Coinpaper Wayland kit."""

from __future__ import annotations

import argparse
import ctypes
import errno
import fcntl
import json
import os
import re
import shlex
import stat
import struct
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from . import helper_arch
from .delivery import (
    CORE_DIR_NAME,
    CORE_LOCK_NAME,
    DESKTOP_NAME,
    ICON_KIT_PATH,
    INSTALL_METADATA_NAME,
    KIT_NAME,
    KIT_VERSION,
    LAUNCHER_NAME,
    LEGACY_MANIFEST_ARCH,
    MANIFEST_NAME,
    MANIFEST_SCHEMA,
    MANIFEST_SCHEMA_V2,
    MANIFEST_SCHEMA_V3,
    DeliveryError,
    build_installed_manifest,
    read_regular_file,
    sha256_bytes,
    universal_helper_path,
    validate_manifest,
    verify_kit,
)

_PROBE_CODE = (
    "import ctypes, os, sys\n"
    "try:\n"
    "    import PySide6, shiboken6\n"
    "    from PySide6 import QtCore, QtGui, QtQml, QtQuick, QtWidgets\n"
    "except BaseException as error:\n"
    "    print(f'cannot import PySide6/Qt: {error}', file=sys.stderr)\n"
    "    raise SystemExit(2)\n"
    "pyside = PySide6.__version__\n"
    "qt = QtCore.qVersion()\n"
    "helper = sys.argv[1]\n"
    "mode = getattr(os, 'RTLD_NOW', 0) | getattr(os, 'RTLD_LOCAL', 0)\n"
    "try:\n"
    "    library = ctypes.CDLL(helper, mode=mode)\n"
    "except OSError as error:\n"
    "    print(\n"
    "        f'cannot load Layer Shell helper {helper} with Python '\n"
    "        f'PySide6 {pyside} and Qt {qt}: missing shared libraries '\n"
    "        f'or incompatible Qt: {error}',\n"
    "        file=sys.stderr,\n"
    "    )\n"
    "    raise SystemExit(3)\n"
    "try:\n"
    "    configure = library.coinpaper_layer_shell_configure\n"
    "    if not callable(configure):\n"
    "        raise AttributeError('symbol is not callable')\n"
    "except AttributeError:\n"
    "    print(\n"
    "        f'Layer Shell helper {helper} does not export '\n"
    "        'coinpaper_layer_shell_configure',\n"
    "        file=sys.stderr,\n"
    "    )\n"
    "    raise SystemExit(4)\n"
    "print(f'{pyside} {qt} layer-shell-ok')\n"
)
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1
_KIT_HELPER_DIRECTORY = ".local/coinpaper-wayland"
_KIT_HELPER_PREFIX = "liblayershell_helper_"
_KIT_HELPER_SOURCE = "coinpaper_wayland/native/layershell_helper.cpp"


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


def applications_dir(env: Mapping[str, str]) -> Path:
    return _data_base(env) / "applications"


def desktop_path(env: Mapping[str, str]) -> Path:
    return applications_dir(env) / DESKTOP_NAME


def icon_path(env: Mapping[str, str]) -> Path:
    return _data_base(env) / ICON_KIT_PATH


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


def _check_existing_installation_paths(target_dir: Path) -> None:
    """Reject symlinks/non-directories before reading installation files."""
    _check_existing_components(
        target_dir, "existing installation directory"
    )
    _check_existing_components(
        target_dir / PurePosixPath(_KIT_HELPER_SOURCE).parent,
        "existing installation helper source directory",
    )
    _check_existing_components(
        target_dir / _KIT_HELPER_DIRECTORY,
        "existing installation helper library directory",
    )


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
            "use --update to update an existing installation"
        )
    _check_existing_components(launcher_dir, "launcher directory")
    if _path_exists(launcher):
        raise InstallError(
            f"refusing to overwrite existing {launcher}"
        )
    return target_dir, launcher_dir, launcher


def _kit_helper_path(
    kit_root: Path,
    manifest: Mapping[str, Any],
    *,
    selected_arch: str | None = None,
) -> Path:
    root = Path(kit_root)
    try:
        source = read_regular_file(
            root / _KIT_HELPER_SOURCE,
            "Layer Shell helper source",
        )
    except DeliveryError as error:
        raise InstallError(
            "verified kit is missing the Layer Shell helper source: "
            f"{_KIT_HELPER_SOURCE}: {error}"
        ) from error
    if manifest.get("schema") == MANIFEST_SCHEMA_V3:
        if selected_arch not in helper_arch.SUPPORTED_ARCHITECTURES:
            raise InstallError(
                "universal kit requires a selected canonical architecture "
                f"(x86_64 or aarch64), got {selected_arch!r}"
            )
        expected = universal_helper_path(selected_arch, source)
        architectures = manifest.get("architectures")
        entry = (
            architectures.get(selected_arch)
            if isinstance(architectures, Mapping)
            else None
        )
        declared = (
            entry.get("helper")
            if isinstance(entry, Mapping)
            else None
        )
        if declared != expected:
            raise InstallError(
                "universal kit Layer Shell helper does not match its "
                f"source digest for {selected_arch}: expected "
                f"{expected}, got {declared!r}"
            )
        return root / declared
    expected = (
        f"{_KIT_HELPER_DIRECTORY}/{_KIT_HELPER_PREFIX}"
        f"{sha256_bytes(source)[:16]}.so"
    )
    matches: list[str] = []
    for entry in manifest["files"]:
        candidate = entry["path"]
        candidate_path = PurePosixPath(candidate)
        if (
            candidate_path.parent.as_posix()
            == _KIT_HELPER_DIRECTORY
            and candidate_path.name.startswith(_KIT_HELPER_PREFIX)
            and candidate_path.name.endswith(".so")
        ):
            matches.append(candidate)
    if expected not in matches:
        if not matches:
            detail = "found 0 helper libraries"
        else:
            detail = "found " + ", ".join(
                sorted(matches)
            )
        raise InstallError(
            "verified kit Layer Shell helper does not match its "
            f"source digest: expected {expected} ({detail})"
        )
    if len(matches) != 1:
        raise InstallError(
            "verified kit must contain exactly one Layer Shell helper "
            f"library in {_KIT_HELPER_DIRECTORY}; expected {expected}, "
            f"found {', '.join(sorted(matches))}"
        )
    return root / matches[0]


def _kit_target_arch(
    manifest: Mapping[str, Any],
    *,
    source: str = "kit manifest",
) -> str:
    if manifest.get("schema") == MANIFEST_SCHEMA_V3:
        architectures = manifest.get("architectures")
        if (
            not isinstance(architectures, Mapping)
            or set(architectures)
            != set(helper_arch.SUPPORTED_ARCHITECTURES)
        ):
            raise InstallError(
                f"{source} architectures must contain canonical "
                "x86_64 and aarch64"
            )
        host = _host_arch()
        if host not in helper_arch.SUPPORTED_ARCHITECTURES:
            raise InstallError(
                f"unsupported host architecture for universal kit: {host}"
            )
        return host
    return _manifest_arch(manifest, source=source)


def _manifest_arch(
    manifest: Mapping[str, Any],
    *,
    source: str = "kit manifest",
) -> str:
    schema = manifest.get("schema")
    if schema == MANIFEST_SCHEMA:
        return LEGACY_MANIFEST_ARCH
    if schema == MANIFEST_SCHEMA_V2:
        value = manifest.get("arch")
        if (
            not isinstance(value, str)
            or value not in helper_arch.SUPPORTED_ARCHITECTURES
        ):
            raise InstallError(
                f"{source} arch must be canonical x86_64 or aarch64, "
                f"got {value!r}"
            )
        return value
    raise InstallError(
        f"{source} has unsupported schema: {schema!r}"
    )


def _host_arch() -> str:
    try:
        return helper_arch.host_arch()
    except helper_arch.HelperArchError as error:
        raise InstallError(
            f"cannot determine host architecture: {error}"
        ) from error


def _read_helper_elf_arch(path: Path, label: str) -> str:
    try:
        data = read_regular_file(path, label)
    except DeliveryError as error:
        raise InstallError(str(error)) from error
    try:
        return helper_arch.elf_arch(data)
    except helper_arch.HelperArchError as error:
        raise InstallError(
            f"invalid {label} ELF header {path}: {error}"
        ) from error


def _python_elf_arch(python_path: Path) -> str:
    try:
        resolved = Path(python_path).resolve(strict=True)
    except OSError as error:
        raise InstallError(
            f"cannot inspect selected Python {python_path}: {error}"
        ) from error
    try:
        info = os.lstat(resolved)
    except OSError as error:
        raise InstallError(
            f"cannot inspect selected Python {python_path}: {error}"
        ) from error
    if not stat.S_ISREG(info.st_mode):
        raise InstallError(
            f"selected Python is not a regular file: {python_path} "
            f"({resolved})"
        )
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(resolved, flags)
    except OSError as error:
        raise InstallError(
            f"cannot read selected Python {python_path}: {error}"
        ) from error
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise InstallError(
                f"selected Python is not a regular file: {python_path} "
                f"({resolved})"
            )
        data = bytearray()
        while len(data) < 64:
            chunk = os.read(descriptor, 64 - len(data))
            if not chunk:
                break
            data.extend(chunk)
    except OSError as error:
        raise InstallError(
            f"cannot read selected Python {python_path}: {error}"
        ) from error
    finally:
        os.close(descriptor)
    raw = bytes(data)
    if len(raw) < 64:
        raise InstallError(
            f"invalid selected Python ELF header {python_path}: "
            f"truncated ELF header: got {len(raw)} bytes, need 64"
        )
    if raw[:4] != b"\x7fELF":
        raise InstallError(
            f"selected Python {python_path} is not an ELF executable"
        )
    if raw[4] != 2:
        raise InstallError(
            f"selected Python {python_path} is not an ELF64 executable: "
            f"EI_CLASS={raw[4]}"
        )
    if raw[5] != 1:
        raise InstallError(
            f"selected Python {python_path} is not little-endian ELF: "
            f"EI_DATA={raw[5]}"
        )
    if raw[6] != 1:
        raise InstallError(
            f"selected Python {python_path} has invalid ELF "
            f"identification version: {raw[6]}"
        )
    e_type, e_machine = struct.unpack_from("<HH", raw, 16)
    e_version = struct.unpack_from("<I", raw, 20)[0]
    e_ehsize = struct.unpack_from("<H", raw, 52)[0]
    if e_type not in (2, 3):
        raise InstallError(
            f"selected Python {python_path} is not an executable ELF: "
            f"e_type={e_type}"
        )
    if e_version != 1 or e_ehsize != 64:
        raise InstallError(
            f"invalid selected Python ELF header {python_path}: "
            f"e_version={e_version}, e_ehsize={e_ehsize}"
        )
    architectures = {
        62: helper_arch.ARCH_X86_64,
        183: helper_arch.ARCH_AARCH64,
    }
    try:
        return architectures[e_machine]
    except KeyError:
        raise InstallError(
            f"unsupported selected Python ELF machine {e_machine}: "
            f"{python_path}; expected x86_64 or aarch64"
        ) from None


def _verify_python_arch(python_path: Path, expected_arch: str) -> str:
    actual = _python_elf_arch(python_path)
    if actual != expected_arch:
        raise InstallError(
            "selected Python architecture mismatch: "
            f"{python_path} is {actual}, expected {expected_arch} "
            "from kit manifest"
        )
    return actual


def _select_update_python(
    python: str | None,
    installed_python: str,
) -> Path:
    if python is not None:
        selected_python = _absolute_path(python, "Python path")
    else:
        try:
            candidate = _absolute_path(
                installed_python, "installed Python path"
            )
        except InstallError:
            candidate = None
        selected_python = (
            candidate
            if candidate is not None and candidate.is_file()
            else _absolute_path(sys.executable, "Python path")
        )
    if not selected_python.is_file():
        raise InstallError(
            f"selected Python interpreter not found: {selected_python}"
        )
    return selected_python


def _verify_kit_architecture(
    root: Path,
    manifest: Mapping[str, Any],
) -> dict[str, Any]:
    if manifest.get("schema") == MANIFEST_SCHEMA_V3:
        host = _host_arch()
        if host not in helper_arch.SUPPORTED_ARCHITECTURES:
            raise InstallError(
                f"unsupported host architecture for universal kit: {host}"
            )
        try:
            source = read_regular_file(
                root / _KIT_HELPER_SOURCE,
                "Layer Shell helper source",
            )
        except DeliveryError as error:
            raise InstallError(
                "verified universal kit is missing the Layer Shell helper "
                f"source: {_KIT_HELPER_SOURCE}: {error}"
            ) from error
        architectures = manifest.get("architectures")
        if (
            not isinstance(architectures, Mapping)
            or set(architectures)
            != set(helper_arch.SUPPORTED_ARCHITECTURES)
        ):
            raise InstallError(
                "universal kit manifest must contain canonical x86_64 "
                "and aarch64 helper entries"
            )
        verified: dict[str, tuple[Path, str]] = {}
        for arch_name in helper_arch.SUPPORTED_ARCHITECTURES:
            entry = architectures.get(arch_name)
            if not isinstance(entry, Mapping) or set(entry) != {"helper"}:
                raise InstallError(
                    f"universal kit manifest architectures.{arch_name} "
                    "has invalid structure"
                )
            relative = entry.get("helper")
            expected = universal_helper_path(arch_name, source)
            if relative != expected:
                raise InstallError(
                    "universal kit Layer Shell helper does not match its "
                    f"source digest for {arch_name}: expected {expected}, "
                    f"got {relative!r}"
                )
            helper_path = root / relative
            helper_actual = _read_helper_elf_arch(
                helper_path,
                f"universal kit {arch_name} Layer Shell helper",
            )
            if helper_actual != arch_name:
                raise InstallError(
                    "kit Layer Shell helper architecture mismatch: "
                    f"manifest architectures.{arch_name} requires "
                    f"{arch_name}, helper ELF is {helper_actual} "
                    f"({helper_path})"
                )
            verified[arch_name] = (helper_path, helper_actual)
        selected_arch = host
        selected_path, selected_actual = verified[selected_arch]
        return {
            "manifest": selected_arch,
            "helper": selected_actual,
            "host": host,
            "helper_path": selected_path,
            "architectures": {
                arch_name: path.relative_to(root).as_posix()
                for arch_name, (path, _actual) in verified.items()
            },
        }
    manifest_arch = _manifest_arch(manifest, source="kit manifest")
    helper_path = _kit_helper_path(root, manifest)
    helper_actual = _read_helper_elf_arch(
        helper_path, "kit Layer Shell helper"
    )
    try:
        helper_arch.verify_arch(helper_actual, manifest_arch)
    except helper_arch.HelperArchError as error:
        raise InstallError(
            "kit Layer Shell helper architecture mismatch: "
            f"manifest requires {manifest_arch}, helper ELF is "
            f"{helper_actual} ({helper_path})"
        ) from error
    host = _host_arch()
    if host != manifest_arch:
        raise InstallError(
            "host architecture mismatch: "
            f"host is {host}, kit manifest requires {manifest_arch}"
        )
    return {
        "manifest": manifest_arch,
        "helper": helper_actual,
        "host": host,
        "helper_path": helper_path,
    }


def _verify_existing_helper_arch(
    target_dir: Path,
    manifest: Mapping[str, Any],
    manifest_arch: str,
) -> str:
    helper_path = _kit_helper_path(target_dir, manifest)
    helper_actual = _read_helper_elf_arch(
        helper_path, "existing installation Layer Shell helper"
    )
    if helper_actual != manifest_arch:
        raise InstallError(
            "existing installation helper architecture mismatch: "
            f"manifest requires {manifest_arch}, helper ELF is "
            f"{helper_actual} ({helper_path})"
        )
    return helper_actual


def _verify_existing_arch_matches_new(
    existing_arch: str,
    new_arch: str,
) -> None:
    if existing_arch != new_arch:
        raise InstallError(
            "existing installation architecture mismatch: "
            f"existing installation is {existing_arch}, "
            f"new kit requires {new_arch}"
        )


def _probe_python(
    python: Path,
    env: Mapping[str, str],
    helper_path: Path | None = None,
) -> dict[str, str]:
    if helper_path is None:
        raise InstallError(
            "Layer Shell helper path is required for compatibility check"
        )
    try:
        result = subprocess.run(
            [
                str(python),
                "-B",
                "-c",
                _PROBE_CODE,
                str(helper_path),
            ],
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
        if result.returncode == 2:
            raise InstallError(
                f"selected Python {python} cannot import PySide6/Qt: "
                f"{detail}"
            )
        if result.returncode == 3:
            raise InstallError(
                "Layer Shell helper is not loadable with selected "
                f"Python {python}: "
                + (
                    detail
                    or "native library failed to load"
                )
            )
        if result.returncode == 4:
            raise InstallError(
                "Layer Shell helper is incompatible with selected "
                f"Python {python}: "
                + (
                    detail
                    or "missing exported symbol "
                    "coinpaper_layer_shell_configure"
                )
            )
        raise InstallError(
            f"selected Python {python} cannot import PySide6/Qt or "
            "load the Layer Shell helper: "
            + (
                detail
                or f"probe exited with status {result.returncode}"
            )
        )
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise InstallError(f"selected Python {python} produced no version info")
    parts = lines[-1].split()
    if len(parts) < 2:
        raise InstallError(
            f"unexpected interpreter version output: {lines[-1]}"
        )
    if len(parts) != 3 or parts[2] != "layer-shell-ok":
        raise InstallError(
            "selected Python did not complete the Layer Shell helper "
            f"compatibility check: {lines[-1]}"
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


_DESKTOP_EXEC_SAFE = re.compile(r"[A-Za-z0-9_./:@+\-]+\Z")
_DESKTOP_ENV = "/usr/bin/env"
_DESKTOP_SETSID = "/usr/bin/setsid"


def _desktop_exec_argument(value: str) -> str:
    percent = value.replace("%", "%%")
    if _DESKTOP_EXEC_SAFE.fullmatch(value):
        return percent
    exec_quoted = (
        '"'
        + percent.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
        + '"'
    )
    # The Desktop Entry string-value escape layer runs before the Exec
    # quoting rules, so every backslash in the quoted form is doubled once
    # more for the file value.
    return exec_quoted.replace("\\", "\\\\")


def _desktop_exec_argument_legacy(value: str) -> str:
    """Exec argument encoding used before the W7.3.1 path fix (2623f75)."""
    escaped = value.replace("%", "%%")
    if _DESKTOP_EXEC_SAFE.fullmatch(value):
        return escaped
    quoted = (
        escaped.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
    )
    return '"' + quoted + '"'


def _desktop_file_bytes_with_exec(
    template: bytes, exec_value: str
) -> bytes:
    try:
        text = template.decode("utf-8")
    except UnicodeDecodeError as error:
        raise InstallError(
            "desktop template is not valid UTF-8"
        ) from error
    lines = text.splitlines(keepends=True)
    replacement = "Exec=" + exec_value
    replaced = 0
    for index, line in enumerate(lines):
        if not line.startswith("Exec="):
            continue
        if line.endswith("\r\n"):
            ending = "\r\n"
        elif line.endswith("\n"):
            ending = "\n"
        else:
            ending = ""
        lines[index] = replacement + ending
        replaced += 1
    if replaced != 1:
        raise InstallError(
            "desktop template must contain exactly one Exec= line"
        )
    return "".join(lines).encode("utf-8")


def _desktop_file_bytes(template: bytes, launcher: Path) -> bytes:
    return _desktop_file_bytes_with_exec(
        template,
        _desktop_launcher_exec(launcher),
    )


def _desktop_file_bytes_legacy(
    template: bytes, launcher: Path
) -> bytes:
    return _desktop_file_bytes_with_exec(
        template,
        f"{_desktop_exec_argument_legacy(str(launcher))} open-settings",
    )


def _desktop_file_bytes_env(template: bytes, launcher: Path) -> bytes:
    """Intermediate /usr/bin/env encoding used by W7.3.1 (626870a)."""
    return _desktop_file_bytes_with_exec(
        template,
        f"{_DESKTOP_ENV} {_desktop_exec_argument(str(launcher))} "
        "open-settings",
    )


def _setsid_available() -> bool:
    return Path(_DESKTOP_SETSID).is_file() and os.access(
        _DESKTOP_SETSID, os.X_OK
    )


def _desktop_exec_with_setsid(launcher: Path) -> str:
    encoded = _desktop_exec_argument(str(launcher))
    return f"{_DESKTOP_SETSID} -- {encoded} open-settings"


def _desktop_exec_with_env_chdir(launcher: Path) -> str:
    # Fallback without util-linux setsid: env changes directory itself and
    # then executes the launcher with its fixed basename, never as an
    # assignment-bearing argument.
    encoded_dir = _desktop_exec_argument(str(launcher.parent))
    encoded_name = _desktop_exec_argument("./" + launcher.name)
    return f"{_DESKTOP_ENV} -C {encoded_dir} {encoded_name} open-settings"


def _desktop_launcher_exec(launcher: Path) -> str:
    if _setsid_available():
        return _desktop_exec_with_setsid(launcher)
    return _desktop_exec_with_env_chdir(launcher)


def _desktop_file_bytes_setsid(
    template: bytes, launcher: Path
) -> bytes:
    return _desktop_file_bytes_with_exec(
        template,
        _desktop_exec_with_setsid(launcher),
    )


def _desktop_file_bytes_env_chdir(
    template: bytes, launcher: Path
) -> bytes:
    return _desktop_file_bytes_with_exec(
        template,
        _desktop_exec_with_env_chdir(launcher),
    )


def _metadata_bytes(
    manifest: dict[str, Any],
    selected_python: Path,
    versions: Mapping[str, str],
    manifest_bytes: bytes,
) -> bytes:
    arch = _manifest_arch(manifest, source="kit manifest")
    metadata = {
        "schema": MANIFEST_SCHEMA_V2,
        "kit": KIT_NAME,
        "kit_version": manifest["kit_version"],
        "arch": arch,
        "python": str(selected_python),
        "pyside6": versions["pyside6"],
        "qt": versions["qt"],
        "core": {
            "tag": manifest["core"]["tag"],
            "commit": manifest["core"]["commit"],
        },
        "manifest_sha256": sha256_bytes(manifest_bytes),
    }
    return (
        json.dumps(
            metadata,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")


def _installed_manifest(
    kit_root: Path,
    manifest: dict[str, Any],
    selected_arch: str,
) -> tuple[dict[str, Any], bytes, dict[str, str]]:
    root = Path(kit_root)
    if manifest.get("schema") == MANIFEST_SCHEMA_V3:
        try:
            installed = build_installed_manifest(
                manifest, selected_arch
            )
        except DeliveryError as error:
            raise InstallError(
                "cannot derive installed manifest for "
                f"{selected_arch}: {error}"
            ) from error
        installed_bytes = (
            json.dumps(
                installed,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n"
        ).encode("utf-8")
        architectures = manifest.get("architectures")
        entry = (
            architectures.get(selected_arch)
            if isinstance(architectures, Mapping)
            else None
        )
        selected_source = (
            entry.get("helper")
            if isinstance(entry, Mapping)
            else None
        )
        if not isinstance(selected_source, str):
            raise InstallError(
                "universal kit manifest is missing the selected "
                f"{selected_arch} Layer Shell helper"
            )
        installed_helper = (
            f"{_KIT_HELPER_DIRECTORY}/"
            f"{PurePosixPath(selected_source).name}"
        )
        installed_paths = {
            item["path"] for item in installed["files"]
        }
        if installed_helper not in installed_paths:
            raise InstallError(
                "installed manifest is missing the selected Layer Shell "
                f"helper: {installed_helper}"
            )
        return (
            installed,
            installed_bytes,
            {installed_helper: selected_source},
        )
    manifest_bytes = _read_regular_or_install_error(
        root / MANIFEST_NAME, "kit manifest"
    )
    return manifest, manifest_bytes, {}


def _copy_verified_kit(
    kit_root: Path,
    staging: Path,
    manifest: dict[str, Any],
    installed_manifest: dict[str, Any],
    installed_manifest_bytes: bytes,
    source_map: Mapping[str, str],
) -> None:
    source_entries = {
        entry["path"]: entry for entry in manifest["files"]
    }
    for entry in sorted(
        installed_manifest["files"], key=lambda item: item["path"]
    ):
        relative = entry["path"]
        source_relative = source_map.get(relative, relative)
        source_entry = source_entries.get(source_relative)
        if source_entry is None:
            raise InstallError(
                "verified kit manifest is missing file: "
                f"{source_relative}"
            )
        data = read_regular_file(
            kit_root / source_relative,
            f"kit file {source_relative}",
        )
        if (
            len(data) != source_entry["size"]
            or sha256_bytes(data) != source_entry["sha256"]
        ):
            raise DeliveryError(
                "kit integrity mismatch: content differs for "
                f"{source_relative}"
            )
        if (
            len(data) != entry["size"]
            or sha256_bytes(data) != entry["sha256"]
        ):
            raise DeliveryError(
                "installed manifest integrity mismatch: content differs "
                f"for {relative}"
            )
        target = staging / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
        os.chmod(
            target, 0o755 if entry["mode"] == "100755" else 0o644
        )
    target = staging / MANIFEST_NAME
    with target.open("xb") as stream:
        stream.write(installed_manifest_bytes)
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


def _read_regular_or_install_error(path: Path, label: str) -> bytes:
    try:
        return read_regular_file(path, label)
    except DeliveryError as error:
        raise InstallError(str(error)) from error


def _load_json_object(raw: bytes, label: str) -> dict[str, Any]:
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InstallError(f"{label} is not valid JSON: {error}") from error
    if not isinstance(document, dict):
        raise InstallError(f"{label} must be a JSON object")
    return document


def _acquire_update_lock(env: Mapping[str, str]) -> int:
    from .instance import default_socket_path

    socket_path = default_socket_path(dict(env))
    lock_path = socket_path.with_name(socket_path.name + ".lock")
    directory = socket_path.parent
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory_info = os.lstat(directory)
    except OSError as error:
        raise InstallError(
            f"cannot prepare instance lock directory {directory}: {error}"
        ) from error
    if (
        stat.S_ISLNK(directory_info.st_mode)
        or not stat.S_ISDIR(directory_info.st_mode)
        or directory_info.st_uid != os.getuid()
        or stat.S_IMODE(directory_info.st_mode) != 0o700
    ):
        raise InstallError(
            f"instance lock directory is not a private user directory: "
            f"{directory}"
        )
    flags = (
        os.O_RDWR
        | os.O_CREAT
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        descriptor = os.open(lock_path, flags, 0o600)
    except OSError as error:
        raise InstallError(
            f"cannot open instance lock {lock_path}: {error}"
        ) from error
    try:
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_uid != os.getuid()
        ):
            raise InstallError(
                f"unexpected instance lock path: {lock_path}"
            )
        try:
            fcntl.flock(
                descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB
            )
        except BlockingIOError:
            raise InstallError(
                "refusing to update or uninstall while Coinpaper Wayland "
                "is running or another update/uninstall is in progress; "
                "quit the application first"
            ) from None
        except OSError as error:
            raise InstallError(
                f"cannot inspect instance lock {lock_path}: {error}"
            ) from error
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _release_update_lock(descriptor: int) -> None:
    try:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        os.close(descriptor)
    except OSError:
        pass


def _scan_existing_tree(
    root: Path,
) -> tuple[dict[str, Path], set[str], set[str]]:
    root_info = os.lstat(root)
    if stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(
        root_info.st_mode
    ):
        raise InstallError(f"not a real installation directory: {root}")
    files: dict[str, Path] = {}
    directories: set[str] = set()
    others: set[str] = set()

    def walk(directory: Path, prefix: str) -> None:
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda item: item.name)
        except OSError as error:
            raise InstallError(
                f"cannot read installation directory {directory}: {error}"
            ) from error
        for entry in entries:
            path = Path(entry.path)
            relative = f"{prefix}/{entry.name}" if prefix else entry.name
            try:
                info = os.lstat(path)
            except OSError as error:
                raise InstallError(
                    f"cannot inspect installation entry {relative}: {error}"
                ) from error
            if stat.S_ISLNK(info.st_mode):
                others.add(relative)
            elif stat.S_ISDIR(info.st_mode):
                directories.add(relative)
                walk(path, relative)
            elif stat.S_ISREG(info.st_mode):
                files[relative] = path
            else:
                others.add(relative)

    walk(root, "")
    return files, directories, others


def _load_existing_installation(
    target_dir: Path,
    launcher: Path,
    expected_launcher_target: str,
) -> dict[str, Any]:
    from .core import (
        CoreExportError,
        load_core_lock,
        verify_exported_runtime,
    )

    _check_existing_installation_paths(target_dir)
    manifest_path = target_dir / MANIFEST_NAME
    manifest_raw = _read_regular_or_install_error(
        manifest_path, "existing installation manifest"
    )
    try:
        manifest = validate_manifest(
            _load_json_object(manifest_raw, "existing manifest")
        )
    except DeliveryError as error:
        raise InstallError(
            f"existing installation is not a valid Coinpaper installation: "
            f"{error}"
        ) from error
    metadata_path = target_dir / INSTALL_METADATA_NAME
    metadata_raw = _read_regular_or_install_error(
        metadata_path, "existing installation metadata"
    )
    metadata = _load_json_object(
        metadata_raw, "existing install.json"
    )
    python_value = _validate_install_metadata(
        metadata, manifest, manifest_raw
    )
    lock_path = target_dir / CORE_LOCK_NAME
    try:
        lock = load_core_lock(lock_path)
        core = manifest["core"]
        if (
            core["tag"] != lock.tag
            or core["commit"] != lock.commit
            or core["files"] != len(lock.files)
            or tuple(core["licenses"]) != lock.licenses
        ):
            raise CoreExportError(
                "manifest core metadata does not match core.lock"
            )
        verify_exported_runtime(
            target_dir / CORE_DIR_NAME, lock_path=lock_path
        )
    except CoreExportError as error:
        raise InstallError(
            f"existing installation Core verification failed: {error}"
        ) from error

    files, directories, others = _scan_existing_tree(target_dir)
    old_files: dict[str, tuple[bytes, int]] = {}
    expected_manifest_dirs = _expected_directories(
        {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    )
    for entry in manifest["files"]:
        relative = entry["path"]
        if relative not in files:
            raise InstallError(
                "existing installation integrity mismatch: "
                f"missing or non-regular file {relative}"
            )
        path = files[relative]
        info = os.lstat(path)
        expected_mode = (
            0o755 if entry["mode"] == "100755" else 0o644
        )
        if stat.S_IMODE(info.st_mode) != expected_mode:
            raise InstallError(
                "existing installation integrity mismatch: "
                f"mode differs for {relative}"
            )
        data = _read_regular_or_install_error(
            path, f"installed file {relative}"
        )
        if (
            len(data) != entry["size"]
            or sha256_bytes(data) != entry["sha256"]
        ):
            raise InstallError(
                "existing installation integrity mismatch: "
                f"content differs for {relative}"
            )
        old_files[relative] = (data, expected_mode)
    manifest_arch = _manifest_arch(
        manifest, source="existing installation manifest"
    )
    _verify_existing_helper_arch(target_dir, manifest, manifest_arch)
    missing_dirs = sorted(expected_manifest_dirs - directories)
    if missing_dirs:
        raise InstallError(
            "existing installation is missing directories: "
            + ", ".join(missing_dirs)
        )
    for name, raw in (
        (MANIFEST_NAME, manifest_raw),
        (INSTALL_METADATA_NAME, metadata_raw),
    ):
        if name not in files:
            raise InstallError(
                f"existing installation metadata file is missing: {name}"
            )
        info = os.lstat(files[name])
        if stat.S_IMODE(info.st_mode) != 0o644:
            raise InstallError(
                f"existing installation metadata mode differs: {name}"
            )
        old_files[name] = (raw, 0o644)
    wrapper_path = target_dir / LAUNCHER_NAME
    if LAUNCHER_NAME not in files:
        raise InstallError(
            "existing installation launcher wrapper is missing"
        )
    wrapper_raw = _read_regular_or_install_error(
        wrapper_path, "existing launcher wrapper"
    )
    expected_wrapper = _wrapper_script(Path(python_value)).encode(
        "utf-8"
    )
    if wrapper_raw != expected_wrapper:
        raise InstallError(
            "existing installation launcher wrapper does not match "
            "its metadata"
        )
    if stat.S_IMODE(os.lstat(wrapper_path).st_mode) != 0o755:
        raise InstallError(
            "existing installation launcher wrapper mode differs"
        )
    old_files[LAUNCHER_NAME] = (wrapper_raw, 0o755)
    try:
        launcher_info = os.lstat(launcher)
    except FileNotFoundError:
        raise InstallError(
            f"existing installation launcher is missing: {launcher}"
        ) from None
    except OSError as error:
        raise InstallError(
            f"cannot inspect existing launcher {launcher}: {error}"
        ) from error
    if not stat.S_ISLNK(launcher_info.st_mode):
        raise InstallError(
            f"existing launcher is not a Coinpaper symlink: {launcher}"
        )
    try:
        launcher_target = os.readlink(launcher)
    except OSError as error:
        raise InstallError(
            f"cannot read existing launcher {launcher}: {error}"
        ) from error
    if launcher_target != expected_launcher_target:
        raise InstallError(
            f"existing launcher does not belong to {target_dir}: {launcher}"
        )
    return {
        "files": old_files,
        "dirs": expected_manifest_dirs,
        "manifest": manifest,
        "metadata": metadata,
        "python": python_value,
        "all_files": set(files),
        "all_dirs": set(directories),
        "all_others": set(others),
        "identity": _directory_identity(target_dir),
    }


def _new_kit_files(
    kit_root: Path,
    manifest: dict[str, Any],
    selected_python: Path,
    versions: Mapping[str, str],
    selected_arch: str,
) -> dict[str, tuple[bytes, int]]:
    installed_manifest, manifest_bytes, source_map = _installed_manifest(
        kit_root, manifest, selected_arch
    )
    wrapper_bytes = _wrapper_script(selected_python).encode("utf-8")
    metadata_bytes = _metadata_bytes(
        installed_manifest, selected_python, versions, manifest_bytes
    )
    source_entries = {
        entry["path"]: entry for entry in manifest["files"]
    }
    files: dict[str, tuple[bytes, int]] = {}
    for entry in installed_manifest["files"]:
        relative = entry["path"]
        source_relative = source_map.get(relative, relative)
        source_entry = source_entries.get(source_relative)
        if source_entry is None:
            raise InstallError(
                "verified kit manifest is missing file: "
                f"{source_relative}"
            )
        data = _read_regular_or_install_error(
            kit_root / source_relative,
            f"kit file {source_relative}",
        )
        if (
            len(data) != source_entry["size"]
            or sha256_bytes(data) != source_entry["sha256"]
        ):
            raise DeliveryError(
                "kit integrity mismatch: content differs for "
                f"{source_relative}"
            )
        if (
            len(data) != entry["size"]
            or sha256_bytes(data) != entry["sha256"]
        ):
            raise DeliveryError(
                "installed manifest integrity mismatch: content differs "
                f"for {relative}"
            )
        files[relative] = (
            data,
            0o755 if entry["mode"] == "100755" else 0o644,
        )
    files[MANIFEST_NAME] = (manifest_bytes, 0o644)
    files[LAUNCHER_NAME] = (wrapper_bytes, 0o755)
    files[INSTALL_METADATA_NAME] = (metadata_bytes, 0o644)
    return files


def _write_file_atomic(
    target: Path, data: bytes, mode: int
) -> None:
    parent = target.parent
    try:
        parent_info = os.lstat(parent)
    except OSError as error:
        raise InstallError(
            f"cannot inspect directory {parent}: {error}"
        ) from error
    if stat.S_ISLNK(parent_info.st_mode) or not stat.S_ISDIR(
        parent_info.st_mode
    ):
        raise InstallError(f"not a real directory: {parent}")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(parent),
    )
    temporary: Path | None = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), mode)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            info = os.lstat(target)
        except FileNotFoundError:
            pass
        else:
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(
                info.st_mode
            ):
                raise InstallError(
                    f"refusing to replace non-regular path: {target}"
                )
        os.replace(temporary, target)
        temporary = None
    except BaseException:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        raise


def _ensure_directories(
    root: Path,
    directories: set[str] | Mapping[str, Any],
    created: list[str] | None,
) -> None:
    for relative in sorted(
        directories,
        key=lambda item: (len(PurePosixPath(item).parts), item),
    ):
        current = root
        for part in PurePosixPath(relative).parts:
            current = current / part
            try:
                info = os.lstat(current)
            except FileNotFoundError:
                try:
                    os.mkdir(current, 0o755)
                except OSError as error:
                    raise InstallError(
                        f"cannot create installation directory "
                        f"{current}: {error}"
                    ) from error
                if created is not None:
                    created.append(current.relative_to(root).as_posix())
                continue
            except OSError as error:
                raise InstallError(
                    f"cannot inspect installation path {current}: {error}"
                ) from error
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(
                info.st_mode
            ):
                raise InstallError(
                    f"installation path is not a real directory: {current}"
                )


def _managed_external_files(
    root: Path,
    manifest: Mapping[str, Any],
    launcher: Path,
    env: Mapping[str, str],
    *,
    tolerate_missing: bool = False,
    desktop_variant: str = "current",
) -> dict[Path, tuple[bytes, int]]:
    paths = {entry["path"] for entry in manifest["files"]}
    result: dict[Path, tuple[bytes, int]] = {}

    def read_optional(relative: str, label: str) -> bytes | None:
        path = root / relative
        if not _path_exists(path):
            if tolerate_missing:
                return None
            raise InstallError(f"{label} is missing: {path}")
        try:
            return read_regular_file(path, label)
        except DeliveryError as error:
            if tolerate_missing and not _path_exists(path):
                return None
            raise InstallError(f"cannot read {label}: {error}") from error

    if DESKTOP_NAME in paths:
        template = read_optional(DESKTOP_NAME, "desktop template")
        if template is not None:
            if desktop_variant == "legacy":
                desktop_content = _desktop_file_bytes_legacy(
                    template, launcher
                )
            elif desktop_variant == "env":
                desktop_content = _desktop_file_bytes_env(
                    template, launcher
                )
            elif desktop_variant == "setsid":
                desktop_content = _desktop_file_bytes_setsid(
                    template, launcher
                )
            elif desktop_variant == "env_chdir":
                desktop_content = _desktop_file_bytes_env_chdir(
                    template, launcher
                )
            elif desktop_variant == "current":
                desktop_content = _desktop_file_bytes(
                    template, launcher
                )
            else:
                raise InstallError(
                    f"unknown desktop variant: {desktop_variant}"
                )
            result[desktop_path(env)] = (
                desktop_content,
                0o644,
            )
    if ICON_KIT_PATH in paths:
        icon = read_optional(ICON_KIT_PATH, "application icon")
        if icon is not None:
            if not icon:
                raise InstallError(
                    f"application icon is empty: {ICON_KIT_PATH}"
                )
            result[icon_path(env)] = (icon, 0o644)
    return result


def _check_new_external_targets(
    files: Mapping[Path, tuple[bytes, int]],
) -> None:
    for path in files:
        _check_existing_components(
            path.parent, "desktop integration directory"
        )
        if _path_exists(path):
            raise InstallError(
                f"refusing to overwrite existing {path}"
            )


def _external_existing_state(
    path: Path,
    expected_candidates: Sequence[tuple[bytes, int]],
    label: str,
) -> tuple[bytes, int, tuple[int, int, int, int]] | None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise InstallError(
            f"cannot inspect {label} {path}: {error}"
        ) from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise InstallError(
            f"refusing to replace non-regular {label}: {path}"
        )
    data = _read_regular_or_install_error(path, f"{label} {path}")
    current_mode = stat.S_IMODE(info.st_mode)
    for expected_data, expected_mode in expected_candidates:
        if data == expected_data and current_mode == expected_mode:
            return (
                data,
                current_mode,
                (
                    info.st_dev,
                    info.st_ino,
                    stat.S_IFMT(info.st_mode),
                    stat.S_IMODE(info.st_mode),
                ),
            )
    raise InstallError(
        f"refusing to replace modified or foreign {label}: {path}"
    )


def _write_temp_external(
    parent: Path, target: Path, data: bytes, mode: int
) -> Path:
    try:
        parent_info = os.lstat(parent)
    except OSError as error:
        raise InstallError(
            f"cannot inspect directory {parent}: {error}"
        ) from error
    if stat.S_ISLNK(parent_info.st_mode) or not stat.S_ISDIR(
        parent_info.st_mode
    ):
        raise InstallError(f"not a real directory: {parent}")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(parent),
    )
    temporary: Path | None = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), mode)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        raise
    assert temporary is not None
    return temporary


def _write_external_new_atomic(
    target: Path, data: bytes, mode: int
) -> tuple[int, int, int, int]:
    temporary = _write_temp_external(
        target.parent, target, data, mode
    )
    try:
        try:
            _rename_no_replace(temporary, target)
        except OSError as error:
            if error.errno == errno.EEXIST:
                raise InstallError(
                    f"refusing to overwrite existing {target}"
                ) from error
            raise
        temporary = None
    except BaseException:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        raise
    info = os.lstat(target)
    return (
        info.st_dev,
        info.st_ino,
        stat.S_IFMT(info.st_mode),
        stat.S_IMODE(info.st_mode),
    )


def _verify_external_identity(
    path: Path,
    expected_data: bytes,
    expected_mode: int,
    expected_identity: tuple[int, int, int, int],
    label: str,
) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError as error:
        raise InstallError(f"{label} disappeared: {path}") from error
    except OSError as error:
        raise InstallError(
            f"cannot inspect {label} {path}: {error}"
        ) from error
    current_identity = (
        info.st_dev,
        info.st_ino,
        stat.S_IFMT(info.st_mode),
        stat.S_IMODE(info.st_mode),
    )
    if (
        stat.S_ISLNK(info.st_mode)
        or not stat.S_ISREG(info.st_mode)
        or current_identity != expected_identity
        or stat.S_IMODE(info.st_mode) != expected_mode
    ):
        raise InstallError(f"{label} changed: {path}")
    current = _read_regular_or_install_error(path, label)
    if current != expected_data:
        raise InstallError(f"{label} changed: {path}")


def _replace_external_atomic(
    target: Path,
    data: bytes,
    mode: int,
    expected_data: bytes,
    expected_mode: int,
    expected_identity: tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    _verify_external_identity(
        target,
        expected_data,
        expected_mode,
        expected_identity,
        "desktop integration file",
    )
    temporary = _write_temp_external(
        target.parent, target, data, mode
    )
    try:
        _verify_external_identity(
            target,
            expected_data,
            expected_mode,
            expected_identity,
            "desktop integration file",
        )
        os.replace(temporary, target)
        temporary = None
    except BaseException:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        raise
    info = os.lstat(target)
    return (
        info.st_dev,
        info.st_ino,
        stat.S_IFMT(info.st_mode),
        stat.S_IMODE(info.st_mode),
    )


def _plan_external_update(
    old_external: Mapping[Path, tuple[bytes, int]],
    new_external: Mapping[Path, tuple[bytes, int]],
    extra_external_variants: Sequence[
        Mapping[Path, tuple[bytes, int]]
    ]
    | None = None,
) -> list[
    tuple[
        Path,
        tuple[bytes, int, tuple[int, int, int, int]] | None,
        tuple[bytes, int] | None,
    ]
]:
    old_states: dict[
        Path, tuple[bytes, int, tuple[int, int, int, int]] | None
    ] = {}
    for path, (data, mode) in old_external.items():
        candidates = [(data, mode)]
        for variant in extra_external_variants or ():
            extra = variant.get(path)
            if extra is not None and extra not in candidates:
                candidates.append(extra)
        _check_existing_components(
            path.parent, "desktop integration directory"
        )
        old_states[path] = _external_existing_state(
            path, candidates, "desktop integration file"
        )
    for path in new_external:
        _check_existing_components(
            path.parent, "desktop integration directory"
        )
        if path not in old_external and _path_exists(path):
            raise InstallError(
                f"refusing to overwrite existing {path}"
            )
    plans: list[
        tuple[
            Path,
            tuple[bytes, int, tuple[int, int, int, int]] | None,
            tuple[bytes, int] | None,
        ]
    ] = []
    for path, (new_data, new_mode) in new_external.items():
        old_state = old_states.get(path)
        if (
            old_state is not None
            and old_state[0] == new_data
            and old_state[1] == new_mode
        ):
            continue
        plans.append((path, old_state, (new_data, new_mode)))
    for path, old_state in old_states.items():
        if path not in new_external and old_state is not None:
            plans.append((path, old_state, None))
    return plans


def _apply_external_change(
    plan: tuple[
        Path,
        tuple[bytes, int, tuple[int, int, int, int]] | None,
        tuple[bytes, int] | None,
    ],
    created_dirs: list[Path],
) -> dict[str, Any]:
    path, old_state, new_state = plan
    if new_state is not None:
        _mkdir_tracked(
            path.parent, created_dirs, "desktop integration"
        )
    if new_state is None:
        assert old_state is not None
        _verify_external_identity(
            path,
            old_state[0],
            old_state[1],
            old_state[2],
            "desktop integration file",
        )
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError as error:
            raise InstallError(
                f"cannot remove {path}: {error}"
            ) from error
        return {
            "path": path,
            "old": (old_state[0], old_state[1]),
            "new": None,
            "new_identity": None,
        }
    if old_state is None:
        identity = _write_external_new_atomic(
            path, new_state[0], new_state[1]
        )
        return {
            "path": path,
            "old": None,
            "new": new_state,
            "new_identity": identity,
        }
    identity = _replace_external_atomic(
        path,
        new_state[0],
        new_state[1],
        old_state[0],
        old_state[1],
        old_state[2],
    )
    return {
        "path": path,
        "old": (old_state[0], old_state[1]),
        "new": new_state,
        "new_identity": identity,
    }


def _rollback_external_changes(
    applied: Sequence[Mapping[str, Any]],
    created_dirs: Sequence[Path],
) -> list[str]:
    errors: list[str] = []
    for record in reversed(applied):
        path = record["path"]
        old = record["old"]
        new = record["new"]
        new_identity = record["new_identity"]
        try:
            if old is None:
                try:
                    info = os.lstat(path)
                except FileNotFoundError:
                    continue
                except OSError as error:
                    errors.append(f"{path}: {error}")
                    continue
                if (
                    stat.S_ISLNK(info.st_mode)
                    or not stat.S_ISREG(info.st_mode)
                ):
                    errors.append(
                        f"{path}: foreign change preserved during rollback"
                    )
                    continue
                current_identity = (
                    info.st_dev,
                    info.st_ino,
                    stat.S_IFMT(info.st_mode),
                    stat.S_IMODE(info.st_mode),
                )
                if (
                    new_identity is None
                    or current_identity != new_identity
                ):
                    errors.append(
                        f"{path}: foreign change preserved during rollback"
                    )
                    continue
                current = _read_regular_or_install_error(
                    path, f"rollback file {path.name}"
                )
                if current != new[0] or stat.S_IMODE(info.st_mode) != new[1]:
                    errors.append(
                        f"{path}: foreign change preserved during rollback"
                    )
                    continue
                os.unlink(path)
            elif new is None:
                try:
                    os.lstat(path)
                except FileNotFoundError:
                    try:
                        _write_external_new_atomic(
                            path, old[0], old[1]
                        )
                    except Exception as error:
                        errors.append(f"{path}: {error}")
                    continue
                except OSError as error:
                    errors.append(f"{path}: {error}")
                    continue
                errors.append(
                    f"{path}: foreign path preserved during rollback"
                )
            else:
                try:
                    _verify_external_identity(
                        path,
                        new[0],
                        new[1],
                        new_identity,
                        "desktop integration file",
                    )
                except InstallError:
                    errors.append(
                        f"{path}: foreign change preserved during rollback"
                    )
                    continue
                _replace_external_atomic(
                    path,
                    old[0],
                    old[1],
                    new[0],
                    new[1],
                    new_identity,
                )
        except Exception as error:
            errors.append(f"{path}: {error}")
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


def _remove_external_created(
    created: Sequence[
        tuple[Path, tuple[int, int, int, int], bytes, int]
    ],
) -> list[str]:
    errors: list[str] = []
    for path, identity, data, mode in reversed(created):
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            continue
        except OSError as error:
            errors.append(f"{path}: {error}")
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            errors.append(
                f"{path}: foreign change preserved during rollback"
            )
            continue
        current_identity = (
            info.st_dev,
            info.st_ino,
            stat.S_IFMT(info.st_mode),
            stat.S_IMODE(info.st_mode),
        )
        if current_identity != identity:
            errors.append(
                f"{path}: foreign change preserved during rollback"
            )
            continue
        current = _read_regular_or_install_error(
            path, f"rollback file {path.name}"
        )
        if current != data or stat.S_IMODE(info.st_mode) != mode:
            errors.append(
                f"{path}: foreign change preserved during rollback"
            )
            continue
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError as error:
            errors.append(f"{path}: {error}")
    return errors


def _remove_external_owned_file(
    path: Path,
    expected_candidates: Sequence[tuple[bytes, int]],
) -> str:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return "absent"
    except OSError as error:
        raise InstallError(
            f"cannot inspect {path}: {error}"
        ) from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        return "preserved"
    data = _read_regular_or_install_error(
        path, f"desktop integration file {path}"
    )
    current_mode = stat.S_IMODE(info.st_mode)
    if not any(
        data == expected_data and current_mode == expected_mode
        for expected_data, expected_mode in expected_candidates
    ):
        return "preserved"
    try:
        os.unlink(path)
    except FileNotFoundError:
        return "absent"
    except OSError as error:
        raise InstallError(
            f"cannot remove {path}: {error}"
        ) from error
    return "removed"


def _rollback_update(
    target_dir: Path,
    old_files: Mapping[str, tuple[bytes, int]],
    new_files: Mapping[str, tuple[bytes, int]],
    changed_files: Mapping[str, tuple[bytes, int] | None],
    created_dirs: list[str],
    old_dirs: set[str],
    identity: tuple[int, int],
) -> list[str]:
    errors: list[str] = []
    if not _path_exists(target_dir):
        return [f"{target_dir}: installation directory missing"]
    try:
        root_info = os.lstat(target_dir)
    except OSError as error:
        return [f"{target_dir}: {error}"]
    if stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(
        root_info.st_mode
    ):
        return [f"{target_dir}: unexpected path preserved"]
    if (root_info.st_dev, root_info.st_ino) != identity:
        return [f"{target_dir}: directory was replaced; preserved"]
    try:
        _ensure_directories(target_dir, old_dirs, None)
    except InstallError as error:
        errors.append(str(error))
    for relative in sorted(changed_files):
        old = old_files.get(relative)
        after = changed_files[relative]
        path = target_dir / relative
        try:
            try:
                current_info = os.lstat(path)
            except FileNotFoundError:
                current_info = None
            if after is None:
                if current_info is None:
                    if old is not None:
                        _write_file_atomic(path, old[0], old[1])
                    continue
                if stat.S_ISLNK(current_info.st_mode) or not stat.S_ISREG(
                    current_info.st_mode
                ):
                    errors.append(
                        f"{path}: unexpected path preserved during rollback"
                    )
                    continue
                if old is not None:
                    current = _read_regular_or_install_error(
                        path, f"rollback file {relative}"
                    )
                    if (
                        current == old[0]
                        and stat.S_IMODE(current_info.st_mode) == old[1]
                    ):
                        continue
                errors.append(
                    f"{path}: foreign change preserved during rollback"
                )
                continue
            if old is None:
                if current_info is None:
                    continue
                if stat.S_ISLNK(current_info.st_mode) or not stat.S_ISREG(
                    current_info.st_mode
                ):
                    errors.append(
                        f"{path}: unexpected path preserved during rollback"
                    )
                    continue
                current = _read_regular_or_install_error(
                    path, f"rollback file {relative}"
                )
                if (
                    current == after[0]
                    and stat.S_IMODE(current_info.st_mode) == after[1]
                ):
                    try:
                        os.unlink(path)
                    except FileNotFoundError:
                        pass
                    except OSError as error:
                        errors.append(f"{path}: {error}")
                else:
                    errors.append(
                        f"{path}: foreign change preserved during rollback"
                    )
                continue
            if current_info is None:
                errors.append(
                    f"{path}: foreign change preserved during rollback"
                )
                continue
            if stat.S_ISLNK(current_info.st_mode) or not stat.S_ISREG(
                current_info.st_mode
            ):
                errors.append(
                    f"{path}: unexpected path preserved during rollback"
                )
                continue
            current = _read_regular_or_install_error(
                path, f"rollback file {relative}"
            )
            current_mode = stat.S_IMODE(current_info.st_mode)
            if current == old[0] and current_mode == old[1]:
                continue
            if current == after[0] and current_mode == after[1]:
                _write_file_atomic(path, old[0], old[1])
                continue
            errors.append(
                f"{path}: foreign change preserved during rollback"
            )
        except Exception as error:
            errors.append(f"{path}: {error}")
    for relative in sorted(set(old_files) - set(changed_files)):
        data, mode = old_files[relative]
        path = target_dir / relative
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            errors.append(
                f"{path}: foreign change preserved during rollback"
            )
            continue
        except OSError as error:
            errors.append(f"{path}: {error}")
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            errors.append(
                f"{path}: unexpected path preserved during rollback"
            )
            continue
        try:
            current = _read_regular_or_install_error(
                path, f"rollback file {relative}"
            )
        except InstallError as error:
            errors.append(f"{path}: {error}")
            continue
        if (
            current != data
            or stat.S_IMODE(info.st_mode) != mode
        ):
            errors.append(
                f"{path}: foreign change preserved during rollback"
            )
    for relative in sorted(
        set(new_files) - set(old_files) - set(changed_files)
    ):
        path = target_dir / relative
        if _path_exists(path):
            errors.append(
                f"{path}: unexpected path preserved during rollback"
            )
    for relative in sorted(
        (
            item
            for item in created_dirs
            if item not in old_dirs
        ),
        key=lambda item: (len(PurePosixPath(item).parts), item),
        reverse=True,
    ):
        path = target_dir / relative
        try:
            os.rmdir(path)
        except FileNotFoundError:
            pass
        except OSError as error:
            if _path_exists(path):
                errors.append(
                    f"{path}: directory retained ({error})"
                )
    return errors


def _update_kit_locked(
    root: Path,
    manifest: dict[str, Any],
    target_dir: Path,
    launcher_dir: Path,
    launcher: Path,
    values: Mapping[str, str],
    python: str | None,
    output: Callable[[str], None],
) -> Path:
    expected_launcher_target = str(target_dir / LAUNCHER_NAME)
    existing = _load_existing_installation(
        target_dir, launcher, expected_launcher_target
    )
    existing_arch = _manifest_arch(
        existing["manifest"], source="existing installation manifest"
    )
    new_arch = _kit_target_arch(manifest, source="kit manifest")
    _verify_existing_arch_matches_new(existing_arch, new_arch)
    helper_path = _kit_helper_path(
        root, manifest, selected_arch=new_arch
    )
    selected_python = _select_update_python(python, existing["python"])
    _verify_python_arch(selected_python, new_arch)
    versions = _probe_python(
        selected_python, values, helper_path
    )
    old_files: dict[str, tuple[bytes, int]] = existing["files"]
    old_dirs: set[str] = existing["dirs"]
    new_files = _new_kit_files(
        root, manifest, selected_python, versions, new_arch
    )
    new_dirs = _expected_directories(
        {relative: "" for relative in new_files}
    )
    old_external = _managed_external_files(
        target_dir, existing["manifest"], launcher, values
    )
    old_external_variants = [
        _managed_external_files(
            target_dir,
            existing["manifest"],
            launcher,
            values,
            desktop_variant=variant,
        )
        for variant in ("legacy", "env", "setsid", "env_chdir")
    ]
    new_external = _managed_external_files(
        root, manifest, launcher, values
    )
    external_plans = _plan_external_update(
        old_external, new_external, old_external_variants
    )
    all_files: set[str] = existing["all_files"]
    all_dirs: set[str] = existing["all_dirs"]
    all_others: set[str] = existing["all_others"]
    for relative in new_files:
        path = target_dir / relative
        if relative in all_dirs:
            raise InstallError(
                f"refusing to replace directory with file: {path}"
            )
        if relative in old_files:
            continue
        if relative in all_files or relative in all_others:
            raise InstallError(
                f"refusing to replace foreign path in installation: {path}"
            )
        parent = PurePosixPath(relative).parent
        while parent != PurePosixPath("."):
            name = parent.as_posix()
            if (
                name in all_files
                or name in old_files
                or name in all_others
            ):
                raise InstallError(
                    "refusing to replace conflicting path in installation: "
                    f"{target_dir / name}"
                )
            parent = parent.parent
    for relative in new_dirs:
        if (
            relative in all_files
            or relative in old_files
            or relative in all_others
        ):
            raise InstallError(
                "refusing to replace conflicting path in installation: "
                f"{target_dir / relative}"
            )
    obsolete = sorted(set(old_files) - set(new_files))
    old_identity = existing["identity"]
    created_dirs: list[str] = []
    external_created_dirs: list[Path] = []
    external_applied: list[dict[str, Any]] = []
    changed_files: dict[str, tuple[bytes, int] | None] = {}
    try:
        if _directory_identity(target_dir) != old_identity:
            raise InstallError(
                f"installation directory changed: {target_dir}"
            )
        _ensure_directories(target_dir, new_dirs, created_dirs)
        for relative in sorted(new_files):
            data, mode = new_files[relative]
            path = target_dir / relative
            if relative in old_files:
                old_data, old_mode = old_files[relative]
                try:
                    info = os.lstat(path)
                except OSError as error:
                    raise InstallError(
                        f"cannot inspect existing file {path}: {error}"
                    ) from error
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(
                    info.st_mode
                ):
                    raise InstallError(
                        f"existing file is no longer regular: {path}"
                    )
                if stat.S_IMODE(info.st_mode) != old_mode:
                    raise InstallError(
                        f"existing file mode changed during update: {path}"
                    )
                current = _read_regular_or_install_error(
                    path, f"existing file {relative}"
                )
                if current != old_data:
                    raise InstallError(
                        f"existing file changed during update: {path}"
                    )
                if old_data == data and old_mode == mode:
                    continue
            elif _path_exists(path):
                raise InstallError(
                    f"refusing to replace foreign path: {path}"
                )
            _write_file_atomic(path, data, mode)
            changed_files[relative] = new_files[relative]
        for relative in obsolete:
            path = target_dir / relative
            old_data, old_mode = old_files[relative]
            try:
                info = os.lstat(path)
            except OSError as error:
                raise InstallError(
                    f"cannot inspect obsolete file {path}: {error}"
                ) from error
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(
                info.st_mode
            ):
                raise InstallError(
                    f"existing file is no longer regular: {path}"
                )
            if stat.S_IMODE(info.st_mode) != old_mode:
                raise InstallError(
                    f"existing file mode changed during update: {path}"
                )
            current = _read_regular_or_install_error(
                path, f"existing file {relative}"
            )
            if current != old_data:
                raise InstallError(
                    f"existing file changed during update: {path}"
                )
            os.unlink(path)
            changed_files[relative] = None
        for relative in sorted(
            old_dirs - new_dirs,
            key=lambda item: (
                len(PurePosixPath(item).parts),
                item,
            ),
            reverse=True,
        ):
            path = target_dir / relative
            if not _path_exists(path):
                continue
            try:
                os.rmdir(path)
            except OSError:
                pass
        from .core import verify_exported_runtime

        verify_exported_runtime(
            target_dir / CORE_DIR_NAME,
            lock_path=target_dir / CORE_LOCK_NAME,
        )
        for plan in external_plans:
            external_applied.append(
                _apply_external_change(
                    plan, external_created_dirs
                )
            )
    except BaseException as error:
        rollback_errors = _rollback_update(
            target_dir,
            old_files,
            new_files,
            changed_files,
            created_dirs,
            old_dirs,
            old_identity,
        )
        rollback_errors.extend(
            _rollback_external_changes(
                external_applied, external_created_dirs
            )
        )
        if rollback_errors:
            raise InstallError(
                f"update failed: {error}; incomplete rollback: "
                + "; ".join(rollback_errors)
            ) from error
        raise
    output(
        f"Updated {KIT_NAME} {existing['metadata']['kit_version']} -> "
        f"{manifest['kit_version']} at {target_dir}"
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
    output(
        "Layer Shell helper loaded by selected Python "
        "(coinpaper_layer_shell_configure verified)."
    )
    output(f"Launcher {launcher}")
    if desktop_path(values) in new_external:
        output(f"Desktop entry {desktop_path(values)}")
    if icon_path(values) in new_external:
        output(f"Icon {icon_path(values)}")
    output(
        "Settings, quote cache, monitor settings, autostart files and "
        "foreign files were preserved."
    )
    return target_dir


def _precheck_update_architecture(
    target_dir: Path,
    manifest: Mapping[str, Any],
    python: str | None,
) -> None:
    """Check existing installation and selected Python arch before locking."""
    _check_existing_installation_paths(target_dir)
    new_arch = _kit_target_arch(manifest, source="kit manifest")
    manifest_path = target_dir / MANIFEST_NAME
    manifest_raw = _read_regular_or_install_error(
        manifest_path, "existing installation manifest"
    )
    try:
        existing_manifest = validate_manifest(
            _load_json_object(manifest_raw, "existing manifest")
        )
    except DeliveryError as error:
        raise InstallError(
            "existing installation is not a valid Coinpaper installation: "
            f"{error}"
        ) from error
    metadata_path = target_dir / INSTALL_METADATA_NAME
    metadata_raw = _read_regular_or_install_error(
        metadata_path, "existing installation metadata"
    )
    metadata = _load_json_object(metadata_raw, "existing install.json")
    python_value = _validate_install_metadata(
        metadata, existing_manifest, manifest_raw
    )
    existing_arch = _manifest_arch(
        existing_manifest, source="existing installation manifest"
    )
    _verify_existing_arch_matches_new(existing_arch, new_arch)
    _verify_existing_helper_arch(
        target_dir, existing_manifest, existing_arch
    )
    selected_python = _select_update_python(python, python_value)
    _verify_python_arch(selected_python, new_arch)


def update_kit(
    kit_root: Path,
    *,
    env: Mapping[str, str] | None = None,
    python: str | None = None,
    output: Callable[[str], None] = print,
) -> Path:
    values = dict(os.environ if env is None else env)
    root = Path(kit_root)
    manifest = verify_kit(root)
    _verify_kit_architecture(root, manifest)
    target_dir = install_dir(values)
    launcher_dir = bin_dir(values)
    launcher = launcher_path(values)
    _check_existing_components(target_dir.parent, "installation directory")
    if not _path_exists(target_dir):
        raise InstallError(f"no existing installation at {target_dir}")
    _check_existing_components(launcher_dir, "launcher directory")
    _precheck_update_architecture(target_dir, manifest, python)
    lock_descriptor = _acquire_update_lock(values)
    try:
        return _update_kit_locked(
            root,
            manifest,
            target_dir,
            launcher_dir,
            launcher,
            values,
            python,
            output,
        )
    finally:
        _release_update_lock(lock_descriptor)


_UNLINK_GUARD: tuple[
    int, str, int, int, int, int, str | None
] | None = None


def _unlink_path(path: Path) -> None:
    guard = _UNLINK_GUARD
    if guard is None:
        os.unlink(path)
        return
    (
        parent_descriptor,
        name,
        expected_device,
        expected_inode,
        expected_type,
        expected_mode,
        expected_link_target,
    ) = guard
    try:
        info = os.lstat(path)
    except OSError as error:
        raise OSError(
            errno.ESTALE,
            f"object changed before removal: {path}: {error}",
            str(path),
        ) from error
    changed = (
        info.st_dev != expected_device
        or info.st_ino != expected_inode
        or stat.S_IFMT(info.st_mode) != expected_type
    )
    if (
        not changed
        and stat.S_ISREG(info.st_mode)
        and stat.S_IMODE(info.st_mode) != expected_mode
    ):
        changed = True
    if not changed and stat.S_ISLNK(info.st_mode):
        try:
            changed = os.readlink(path) != expected_link_target
        except OSError:
            changed = True
    if changed:
        raise OSError(
            errno.ESTALE,
            f"object changed before removal: {path}",
            str(path),
        )
    os.unlink(name, dir_fd=parent_descriptor)


def _unlink_guarded(
    path: Path,
    parent_descriptor: int,
    name: str,
    identity: tuple[int, int, int, int],
    link_target: str | None = None,
) -> None:
    global _UNLINK_GUARD
    previous = _UNLINK_GUARD
    device, inode, expected_type, expected_mode = identity
    _UNLINK_GUARD = (
        parent_descriptor,
        name,
        device,
        inode,
        expected_type,
        expected_mode,
        link_target,
    )
    try:
        _unlink_path(path)
    finally:
        _UNLINK_GUARD = previous


def _open_owned_parent(
    target_dir: Path,
    relative: str,
    dir_identities: Mapping[str, tuple[int, int]],
) -> tuple[int, str]:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    current_descriptor: int | None = None
    try:
        current_descriptor = os.open(target_dir, flags)
        root_info = os.fstat(current_descriptor)
        root_identity = dir_identities.get("")
        if (
            root_identity is None
            or (root_info.st_dev, root_info.st_ino) != root_identity
        ):
            raise OSError(
                errno.ESTALE,
                f"installation directory changed: {target_dir}",
            )
        parts = PurePosixPath(relative).parts
        prefix = ""
        for part in parts[:-1]:
            prefix = f"{prefix}/{part}" if prefix else part
            child_descriptor = os.open(
                part, flags, dir_fd=current_descriptor
            )
            os.close(current_descriptor)
            current_descriptor = child_descriptor
            child_info = os.fstat(current_descriptor)
            expected = dir_identities.get(prefix)
            if (
                expected is None
                or (child_info.st_dev, child_info.st_ino) != expected
            ):
                raise OSError(
                    errno.ESTALE,
                    "directory changed before removal: "
                    f"{target_dir / prefix}",
                )
        return current_descriptor, parts[-1]
    except BaseException:
        if current_descriptor is not None:
            try:
                os.close(current_descriptor)
            except OSError:
                pass
        raise


def _safe_unlink_owned(
    target_dir: Path,
    relative: str,
    dir_identities: Mapping[str, tuple[int, int]],
    identity: tuple[int, int, int, int],
) -> None:
    parent_descriptor, name = _open_owned_parent(
        target_dir, relative, dir_identities
    )
    try:
        _unlink_guarded(
            target_dir / relative,
            parent_descriptor,
            name,
            identity,
        )
    finally:
        os.close(parent_descriptor)


def _same_directory_identity(
    path: Path, expected: tuple[int, int]
) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return (
        stat.S_ISDIR(info.st_mode)
        and not stat.S_ISLNK(info.st_mode)
        and (info.st_dev, info.st_ino) == expected
    )


def _restore_file_no_replace(
    target: Path, data: bytes, mode: int
) -> None:
    parent = target.parent
    try:
        parent_info = os.lstat(parent)
    except OSError as error:
        raise InstallError(
            f"cannot inspect directory {parent}: {error}"
        ) from error
    if stat.S_ISLNK(parent_info.st_mode) or not stat.S_ISDIR(
        parent_info.st_mode
    ):
        raise InstallError(f"not a real directory: {parent}")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.restore-",
        suffix=".tmp",
        dir=str(parent),
    )
    temporary: Path | None = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), mode)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            _rename_no_replace(temporary, target)
        except OSError as error:
            if error.errno == errno.EEXIST:
                raise InstallError(
                    "cannot restore metadata; existing file preserved: "
                    f"{target}"
                ) from error
            raise
        temporary = None
    except BaseException:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        raise


def _validate_install_metadata(
    metadata: dict[str, Any],
    manifest: dict[str, Any],
    manifest_raw: bytes,
) -> str:
    if not isinstance(metadata, dict):
        raise InstallError("existing installation metadata is invalid")
    manifest_arch = _manifest_arch(
        manifest, source="existing installation manifest"
    )
    schema = metadata.get("schema")
    if type(schema) is not int or schema not in (
        MANIFEST_SCHEMA,
        MANIFEST_SCHEMA_V2,
    ):
        raise InstallError(
            "existing installation metadata has unsupported schema: "
            f"{schema!r}"
        )
    keys = {
        "schema",
        "kit",
        "kit_version",
        "python",
        "pyside6",
        "qt",
        "core",
        "manifest_sha256",
    }
    metadata_arch = LEGACY_MANIFEST_ARCH
    if schema == MANIFEST_SCHEMA_V2:
        if "arch" not in metadata:
            raise InstallError(
                "existing installation metadata schema 2 requires arch"
            )
        arch_value = metadata["arch"]
        if (
            not isinstance(arch_value, str)
            or arch_value not in helper_arch.SUPPORTED_ARCHITECTURES
        ):
            raise InstallError(
                "existing installation metadata arch must be canonical "
                f"x86_64 or aarch64, got {arch_value!r}"
            )
        metadata_arch = arch_value
        keys.add("arch")
    if set(metadata) != keys:
        raise InstallError("existing installation metadata is invalid")
    if (
        metadata["kit"] != KIT_NAME
        or metadata["kit_version"] != manifest["kit_version"]
    ):
        raise InstallError(
            "existing installation does not belong to Coinpaper Wayland"
        )
    if metadata_arch != manifest_arch:
        raise InstallError(
            "existing installation metadata architecture mismatch: "
            f"install.json is {metadata_arch}, manifest requires "
            f"{manifest_arch}"
        )
    python_value = metadata["python"]
    if (
        not isinstance(python_value, str)
        or not python_value
        or ".." in Path(python_value).parts
        or not Path(python_value).is_absolute()
    ):
        raise InstallError(
            "existing installation metadata has invalid Python path"
        )
    if not all(
        isinstance(metadata[key], str) and metadata[key]
        for key in ("pyside6", "qt")
    ):
        raise InstallError(
            "existing installation metadata has invalid versions"
        )
    metadata_core = metadata["core"]
    if (
        not isinstance(metadata_core, dict)
        or set(metadata_core) != {"tag", "commit"}
        or metadata_core["tag"] != manifest["core"]["tag"]
        or metadata_core["commit"] != manifest["core"]["commit"]
        or not isinstance(metadata["manifest_sha256"], str)
        or metadata["manifest_sha256"] != sha256_bytes(manifest_raw)
    ):
        raise InstallError(
            "existing installation metadata does not match its manifest"
        )
    return python_value


def _load_uninstall_installation(
    target_dir: Path,
) -> dict[str, Any]:
    manifest_path = target_dir / MANIFEST_NAME
    manifest_raw = _read_regular_or_install_error(
        manifest_path, "installation manifest"
    )
    try:
        manifest = validate_manifest(
            _load_json_object(manifest_raw, "installation manifest")
        )
    except DeliveryError as error:
        raise InstallError(
            "refusing to uninstall: target is not a valid Coinpaper "
            f"installation: {error}"
        ) from error
    metadata_path = target_dir / INSTALL_METADATA_NAME
    if not _path_exists(metadata_path):
        raise InstallError(
            "refusing to uninstall: missing install.json; cannot "
            "confirm a Coinpaper installation"
        )
    metadata_raw = _read_regular_or_install_error(
        metadata_path, "installation metadata"
    )
    metadata = _load_json_object(
        metadata_raw, "installation metadata"
    )
    python_value = _validate_install_metadata(
        metadata, manifest, manifest_raw
    )
    files, directories, others = _scan_existing_tree(target_dir)
    expected_files: dict[str, tuple[str, int]] = {
        entry["path"]: (
            entry["sha256"],
            0o755 if entry["mode"] == "100755" else 0o644,
        )
        for entry in manifest["files"]
    }
    expected_files[MANIFEST_NAME] = (
        sha256_bytes(manifest_raw),
        0o644,
    )
    expected_files[INSTALL_METADATA_NAME] = (
        sha256_bytes(metadata_raw),
        0o644,
    )
    wrapper_bytes = _wrapper_script(Path(python_value)).encode(
        "utf-8"
    )
    expected_files[LAUNCHER_NAME] = (
        sha256_bytes(wrapper_bytes),
        0o755,
    )
    owned_dirs = _expected_directories(
        {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    )
    removable: list[str] = []
    modified: set[str] = set()
    for relative, (expected_hash, expected_mode) in expected_files.items():
        if relative in files:
            path = files[relative]
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(
                info.st_mode
            ):
                modified.add(relative)
                continue
            data = _read_regular_or_install_error(
                path, f"installed file {relative}"
            )
            if (
                stat.S_IMODE(info.st_mode) != expected_mode
                or sha256_bytes(data) != expected_hash
            ):
                modified.add(relative)
                continue
            removable.append(relative)
        elif relative in others or relative in directories:
            modified.add(relative)
    identity = _directory_identity(target_dir)
    dir_identities: dict[str, tuple[int, int]] = {"": identity}
    for relative in sorted(directories):
        info = os.lstat(target_dir / relative)
        if stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(
            info.st_mode
        ):
            dir_identities[relative] = (info.st_dev, info.st_ino)
    file_identities: dict[str, tuple[int, int, int, int]] = {}
    for relative, path in files.items():
        info = os.lstat(path)
        if stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(
            info.st_mode
        ):
            file_identities[relative] = (
                info.st_dev,
                info.st_ino,
                stat.S_IFMT(info.st_mode),
                stat.S_IMODE(info.st_mode),
            )
    return {
        "manifest": manifest,
        "metadata": metadata,
        "manifest_raw": manifest_raw,
        "metadata_raw": metadata_raw,
        "expected_files": expected_files,
        "files": files,
        "dirs": directories,
        "others": others,
        "removable": removable,
        "modified": modified,
        "owned_dirs": owned_dirs,
        "identity": identity,
        "dir_identities": dir_identities,
        "file_identities": file_identities,
    }


def _remove_checked_launcher(
    launcher: Path,
    expected_target: str,
    initial_identity: tuple[int, int, int, int] | None,
) -> list[str]:
    try:
        info = os.lstat(launcher)
    except FileNotFoundError:
        return []
    except OSError as error:
        return [f"{launcher}: {error}"]
    if not stat.S_ISLNK(info.st_mode):
        return [f"{launcher}: launcher changed before removal; preserved"]
    try:
        target = os.readlink(launcher)
    except OSError as error:
        return [f"{launcher}: {error}"]
    if target != expected_target:
        return [f"{launcher}: launcher changed before removal; preserved"]
    current_identity = (
        info.st_dev,
        info.st_ino,
        stat.S_IFMT(info.st_mode),
        stat.S_IMODE(info.st_mode),
    )
    if (
        initial_identity is None
        or current_identity != initial_identity
    ):
        return [f"{launcher}: launcher identity changed; preserved"]
    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        parent_descriptor = os.open(launcher.parent, flags)
    except OSError as error:
        return [f"{launcher}: {error}"]
    try:
        try:
            _unlink_guarded(
                launcher,
                parent_descriptor,
                launcher.name,
                initial_identity,
                expected_target,
            )
        except FileNotFoundError:
            pass
        except OSError as error:
            return [f"{launcher}: {error}; preserved"]
    finally:
        os.close(parent_descriptor)
    return []


def _uninstall_locked(
    target_dir: Path,
    launcher: Path,
    values: Mapping[str, str],
    output: Callable[[str], None],
) -> None:
    from .autostart import AutostartError, AutostartManager

    target_exists = _path_exists(target_dir)
    manifest_path = target_dir / MANIFEST_NAME
    metadata_path = target_dir / INSTALL_METADATA_NAME
    has_manifest = target_exists and _path_exists(manifest_path)
    has_metadata = target_exists and _path_exists(metadata_path)
    if target_exists and not has_manifest and not has_metadata:
        output(
            "Coinpaper Wayland is not installed; existing files in "
            f"{target_dir} were preserved."
        )
        return None
    if target_exists and has_manifest != has_metadata:
        missing = (
            INSTALL_METADATA_NAME if has_manifest else MANIFEST_NAME
        )
        raise InstallError(
            f"refusing to uninstall: missing {missing}; cannot confirm "
            "a Coinpaper installation"
        )
    installation = (
        _load_uninstall_installation(target_dir)
        if target_exists
        else None
    )
    if installation is not None and not _same_directory_identity(
        target_dir, installation["identity"]
    ):
        raise InstallError(
            "refusing to uninstall: installation directory changed: "
            f"{target_dir}"
        )
    expected_launcher_target = str(target_dir / LAUNCHER_NAME)
    launcher_owned = False
    launcher_identity: tuple[int, int, int, int] | None = None
    preserved: list[str] = []
    if _path_exists(launcher):
        try:
            launcher_info = os.lstat(launcher)
        except OSError as error:
            raise InstallError(
                f"cannot inspect launcher {launcher}: {error}"
            ) from error
        if (
            stat.S_ISLNK(launcher_info.st_mode)
            and os.readlink(launcher) == expected_launcher_target
        ):
            launcher_owned = True
            launcher_identity = (
                launcher_info.st_dev,
                launcher_info.st_ino,
                stat.S_IFMT(launcher_info.st_mode),
                stat.S_IMODE(launcher_info.st_mode),
            )
        else:
            preserved.append(
                f"{launcher}: foreign or modified launcher preserved"
            )
    try:
        manager = AutostartManager(
            env=dict(values),
            launch_command=["coinpaper-wayland"],
        )
        autostart_change, autostart_preserved = (
            manager.remove_all_entries_change()
        )
    except AutostartError as error:
        raise InstallError(
            f"cannot remove autostart entries: {error}"
        ) from error
    errors: list[str] = []
    autostart_paths = list(autostart_change.paths)
    for warning in autostart_preserved:
        preserved.append(f"autostart config preserved: {warning}")

    if not target_exists:
        if launcher_owned:
            errors.extend(
                _remove_checked_launcher(
                    launcher,
                    expected_launcher_target,
                    launcher_identity,
                )
            )
        for item in preserved:
            output(f"Preserved {item}")
        if errors:
            raise InstallError(
                "incomplete uninstallation: " + "; ".join(errors)
            )
        if launcher_owned or autostart_paths:
            output("Removed remaining Coinpaper Wayland files.")
        else:
            output("Coinpaper Wayland is not installed.")
        return None

    assert installation is not None
    expected_external = _managed_external_files(
        target_dir,
        installation["manifest"],
        launcher,
        values,
        tolerate_missing=True,
    )
    external_variants = [
        _managed_external_files(
            target_dir,
            installation["manifest"],
            launcher,
            values,
            tolerate_missing=True,
            desktop_variant=variant,
        )
        for variant in ("legacy", "env", "setsid", "env_chdir")
    ]
    removed_external: list[Path] = []
    for path, (data, mode) in sorted(expected_external.items()):
        candidates = [(data, mode)]
        for variant in external_variants:
            extra = variant.get(path)
            if extra is not None and extra not in candidates:
                candidates.append(extra)
        try:
            state = _remove_external_owned_file(path, candidates)
        except InstallError as error:
            raise InstallError(
                f"cannot remove desktop integration files: {error}"
            ) from error
        if state == "preserved":
            preserved.append(
                f"{path}: foreign or modified desktop integration "
                "file preserved"
            )
        elif state == "removed":
            removed_external.append(path)
    identity = installation["identity"]
    dir_identities = installation["dir_identities"]
    file_identities = installation["file_identities"]
    modified: set[str] = set(installation["modified"])
    removable = sorted(installation["removable"])
    aborted = False
    for relative in removable:
        if relative in (MANIFEST_NAME, INSTALL_METADATA_NAME):
            continue
        path = target_dir / relative
        if not _same_directory_identity(target_dir, identity):
            errors.append(
                f"{target_dir}: installation directory was replaced; "
                "preserved"
            )
            aborted = True
            break
        expected_hash, expected_mode = installation[
            "expected_files"
        ][relative]
        expected_identity = file_identities.get(relative)
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            continue
        except OSError as error:
            errors.append(f"{path}: {error}")
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(
            info.st_mode
        ):
            modified.add(relative)
            continue
        current_identity = (
            info.st_dev,
            info.st_ino,
            stat.S_IFMT(info.st_mode),
            stat.S_IMODE(info.st_mode),
        )
        if (
            expected_identity is None
            or current_identity != expected_identity
        ):
            errors.append(f"{path}: file identity changed; preserved")
            continue
        try:
            data = _read_regular_or_install_error(
                path, f"installed file {relative}"
            )
        except InstallError as error:
            errors.append(f"{path}: {error}")
            continue
        if (
            stat.S_IMODE(info.st_mode) != expected_mode
            or sha256_bytes(data) != expected_hash
        ):
            modified.add(relative)
            continue
        try:
            _safe_unlink_owned(
                target_dir,
                relative,
                dir_identities,
                expected_identity,
            )
        except FileNotFoundError:
            pass
        except OSError as error:
            if error.errno == errno.ESTALE:
                errors.append(
                    f"{path}: {error.strerror}; preserved"
                )
                if not _same_directory_identity(target_dir, identity):
                    aborted = True
                    break
            else:
                errors.append(f"{path}: {error}")
        if not _same_directory_identity(target_dir, identity):
            errors.append(
                f"{target_dir}: installation directory was replaced; "
                "preserved"
            )
            aborted = True
            break
    if launcher_owned and not errors and not aborted:
        errors.extend(
            _remove_checked_launcher(
                launcher,
                expected_launcher_target,
                launcher_identity,
            )
        )
    if not errors and not aborted:
        for relative in sorted(
            installation["owned_dirs"],
            key=lambda item: (
                len(PurePosixPath(item).parts),
                item,
            ),
            reverse=True,
        ):
            if relative not in installation["dirs"]:
                continue
            if not _same_directory_identity(target_dir, identity):
                errors.append(
                    f"{target_dir}: installation directory was "
                    "replaced; preserved"
                )
                aborted = True
                break
            path = target_dir / relative
            expected_dir_identity = dir_identities.get(relative)
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                continue
            except OSError as error:
                errors.append(f"{path}: {error}")
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(
                info.st_mode
            ):
                continue
            if (
                expected_dir_identity is None
                or (info.st_dev, info.st_ino)
                != expected_dir_identity
            ):
                errors.append(
                    f"{path}: directory identity changed; preserved"
                )
                continue
            try:
                parent_descriptor, name = _open_owned_parent(
                    target_dir, relative, dir_identities
                )
            except OSError as error:
                errors.append(f"{path}: {error}; preserved")
                continue
            try:
                try:
                    current = os.stat(
                        name,
                        dir_fd=parent_descriptor,
                        follow_symlinks=False,
                    )
                except OSError as error:
                    errors.append(f"{path}: {error}")
                    continue
                if (
                    not stat.S_ISDIR(current.st_mode)
                    or (current.st_dev, current.st_ino)
                    != expected_dir_identity
                ):
                    errors.append(
                        f"{path}: directory changed before removal; "
                        "preserved"
                    )
                    continue
                try:
                    os.rmdir(name, dir_fd=parent_descriptor)
                except FileNotFoundError:
                    pass
                except OSError as error:
                    if error.errno not in (
                        errno.ENOTEMPTY,
                        errno.EEXIST,
                    ):
                        errors.append(f"{path}: {error}")
            finally:
                os.close(parent_descriptor)
    metadata_removed: set[str] = set()

    def restore_install_metadata() -> None:
        if INSTALL_METADATA_NAME not in metadata_removed:
            return
        path = target_dir / INSTALL_METADATA_NAME
        try:
            if not _same_directory_identity(target_dir, identity):
                raise InstallError(
                    f"{target_dir}: installation directory changed; "
                    f"cannot restore {path.name}"
                )
            _restore_file_no_replace(
                path, installation["metadata_raw"], 0o644
            )
        except Exception as error:
            errors.append(f"{path}: {error}")

    if not errors and not aborted:
        for relative in (INSTALL_METADATA_NAME, MANIFEST_NAME):
            if not _same_directory_identity(target_dir, identity):
                errors.append(
                    f"{target_dir}: installation directory was "
                    "replaced; preserved"
                )
                aborted = True
                restore_install_metadata()
                break
            path = target_dir / relative
            expected_hash, expected_mode = installation[
                "expected_files"
            ][relative]
            expected_identity = file_identities.get(relative)
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                errors.append(
                    f"{path}: metadata missing before removal; "
                    "preserved"
                )
                restore_install_metadata()
                break
            except OSError as error:
                errors.append(f"{path}: {error}")
                restore_install_metadata()
                break
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(
                info.st_mode
            ):
                errors.append(
                    f"{path}: metadata identity changed; preserved"
                )
                restore_install_metadata()
                break
            current_identity = (
                info.st_dev,
                info.st_ino,
                stat.S_IFMT(info.st_mode),
                stat.S_IMODE(info.st_mode),
            )
            if (
                expected_identity is None
                or current_identity != expected_identity
            ):
                errors.append(
                    f"{path}: metadata identity changed; preserved"
                )
                restore_install_metadata()
                break
            try:
                data = _read_regular_or_install_error(
                    path, f"installation metadata {relative}"
                )
            except InstallError as error:
                errors.append(f"{path}: {error}")
                restore_install_metadata()
                break
            if (
                stat.S_IMODE(info.st_mode) != expected_mode
                or sha256_bytes(data) != expected_hash
            ):
                errors.append(
                    f"{path}: metadata modified; preserved"
                )
                restore_install_metadata()
                break
            try:
                _safe_unlink_owned(
                    target_dir,
                    relative,
                    dir_identities,
                    expected_identity,
                )
            except Exception as error:
                errors.append(f"{path}: {error}")
                restore_install_metadata()
                break
            metadata_removed.add(relative)
    if not errors and not aborted:
        if not _same_directory_identity(target_dir, identity):
            errors.append(
                f"{target_dir}: installation directory was replaced; "
                "preserved"
            )
        else:
            flags = (
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0)
            )
            parent_descriptor: int | None = None
            try:
                parent_descriptor = os.open(
                    target_dir.parent, flags
                )
                try:
                    info = os.stat(
                        target_dir.name,
                        dir_fd=parent_descriptor,
                        follow_symlinks=False,
                    )
                except OSError as error:
                    errors.append(
                        f"{target_dir}: {error}; preserved"
                    )
                else:
                    if (
                        not stat.S_ISDIR(info.st_mode)
                        or (info.st_dev, info.st_ino) != identity
                    ):
                        errors.append(
                            f"{target_dir}: installation directory "
                            "was replaced; preserved"
                        )
                    else:
                        try:
                            os.rmdir(
                                target_dir.name,
                                dir_fd=parent_descriptor,
                            )
                        except FileNotFoundError:
                            pass
                        except OSError as error:
                            if error.errno not in (
                                errno.ENOTEMPTY,
                                errno.EEXIST,
                            ):
                                errors.append(
                                    f"{target_dir}: {error}"
                                )
            except OSError as error:
                errors.append(f"{target_dir}: {error}")
            finally:
                if parent_descriptor is not None:
                    os.close(parent_descriptor)
    for relative in sorted(modified):
        preserved.append(
            f"{target_dir / relative}: modified file preserved"
        )
    if _path_exists(target_dir):
        if not _same_directory_identity(target_dir, identity):
            preserved.append(
                f"{target_dir}: replacement directory preserved"
            )
        else:
            try:
                files, directories, others = _scan_existing_tree(
                    target_dir
                )
            except InstallError:
                preserved.append(
                    f"{target_dir}: installation directory changed; "
                    "preserved"
                )
            else:
                remaining = sorted(set(files) | set(others))
                if remaining:
                    preserved.append(
                        "remaining paths in installation: "
                        + ", ".join(
                            str(target_dir / item)
                            for item in remaining
                        )
                    )
                elif directories:
                    preserved.append(
                        "remaining directories in installation: "
                        f"{target_dir}"
                    )
    for item in preserved:
        output(f"Preserved {item}")
    if errors:
        raise InstallError(
            "incomplete uninstallation: " + "; ".join(errors)
        )
    output(
        f"Removed Coinpaper Wayland application files from {target_dir}"
        if not target_dir.exists()
        else f"Removed owned Coinpaper Wayland files from {target_dir}"
    )
    if launcher_owned:
        output(f"Removed launcher {launcher}")
    if desktop_path(values) in removed_external:
        output(f"Removed desktop entry {desktop_path(values)}")
    if icon_path(values) in removed_external:
        output(f"Removed icon {icon_path(values)}")
    if autostart_paths:
        output(
            "Removed managed autostart entries from: "
            + ", ".join(str(path) for path in autostart_paths)
        )
    output(
        "User settings, quote cache and compositor configuration "
        "were preserved."
    )
    return None

def uninstall_kit(
    *,
    env: Mapping[str, str] | None = None,
    output: Callable[[str], None] = print,
) -> None:
    values = dict(os.environ if env is None else env)
    target_dir = install_dir(values)
    launcher_dir = bin_dir(values)
    launcher = launcher_path(values)
    _check_existing_components(target_dir.parent, "installation directory")
    _check_existing_components(launcher_dir, "launcher directory")
    lock_descriptor = _acquire_update_lock(values)
    try:
        _uninstall_locked(
            target_dir, launcher, values, output
        )
    finally:
        _release_update_lock(lock_descriptor)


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
    architecture = _verify_kit_architecture(root, manifest)
    expected_arch = architecture["manifest"]
    target_dir, launcher_dir, launcher = _check_targets(values)
    external_files = _managed_external_files(
        root, manifest, launcher, values
    )
    _check_new_external_targets(external_files)
    helper_path = architecture["helper_path"]
    selected_python = _absolute_path(
        python or sys.executable, "Python path"
    )
    if not selected_python.is_file():
        raise InstallError(
            f"selected Python interpreter not found: {selected_python}"
        )
    _verify_python_arch(selected_python, expected_arch)
    versions = _probe_python(
        selected_python, values, helper_path
    )
    installed_manifest, installed_manifest_bytes, source_map = (
        _installed_manifest(root, manifest, expected_arch)
    )
    wrapper_bytes = _wrapper_script(selected_python).encode("utf-8")
    metadata_bytes = _metadata_bytes(
        installed_manifest,
        selected_python,
        versions,
        installed_manifest_bytes,
    )
    expected_files = {
        entry["path"]: entry["sha256"]
        for entry in installed_manifest["files"]
    }
    expected_files[MANIFEST_NAME] = sha256_bytes(
        installed_manifest_bytes
    )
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
    external_created: list[
        tuple[Path, tuple[int, int, int, int], bytes, int]
    ] = []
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
        _copy_verified_kit(
            root,
            staging,
            manifest,
            installed_manifest,
            installed_manifest_bytes,
            source_map,
        )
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
        for path, (data, mode) in sorted(external_files.items()):
            _mkdir_tracked(
                path.parent, created_dirs, "desktop integration"
            )
            identity = _write_external_new_atomic(
                path, data, mode
            )
            external_created.append(
                (path, identity, data, mode)
            )
    except BaseException as error:
        rollback_errors = _remove_external_created(
            external_created
        )
        rollback_errors.extend(
            _remove_install_artifacts(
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
    output(
        "Layer Shell helper loaded by selected Python "
        "(coinpaper_layer_shell_configure verified)."
    )
    output(f"Launcher {launcher}")
    if desktop_path(values) in external_files:
        output(f"Desktop entry {desktop_path(values)}")
    if icon_path(values) in external_files:
        output(f"Icon {icon_path(values)}")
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--update",
        action="store_true",
        help="update an existing Coinpaper Wayland installation",
    )
    mode.add_argument(
        "--uninstall",
        action="store_true",
        help="safely remove the Coinpaper Wayland installation",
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
        if args.uninstall:
            uninstall_kit()
        elif args.update:
            update_kit(kit_root, python=args.python)
        else:
            install_kit(kit_root, python=args.python)
    except (DeliveryError, InstallError, OSError, ValueError) as error:
        print(f"{KIT_NAME} installer: error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
