#!/usr/bin/env python3
"""Install a verified standalone Coinpaper Wayland kit for the current user."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path, PurePosixPath

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_KIT_NAME = "coinpaper-wayland"
_MANIFEST_NAME = "manifest.json"
_REGULAR_MODES = frozenset({"100644", "100755"})
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_REQUIRED_FILES = frozenset(
    {
        "install.py",
        "install.sh",
        "uninstall.sh",
        "launch.py",
        "core.lock",
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "coinpaper_wayland/__init__.py",
        "coinpaper_wayland/application.py",
        "coinpaper_wayland/delivery.py",
        "coinpaper_wayland/installer.py",
    }
)


class _PrecheckError(RuntimeError):
    pass


def _validate_rel_path(name: object) -> str:
    if not isinstance(name, str) or not name:
        raise _PrecheckError(f"unsafe kit path: {name!r}")
    if any(char in name for char in ("\0", "\n", "\r", "\\")):
        raise _PrecheckError(f"unsafe kit path: {name!r}")
    parts = name.split("/")
    if (
        name.startswith("/")
        or name.endswith("/")
        or any(part in ("", ".", "..") for part in parts)
        or PurePosixPath(name).as_posix() != name
    ):
        raise _PrecheckError(f"unsafe kit path: {name!r}")
    return name


def _read_regular(path: Path, label: str) -> bytes:
    try:
        info = os.lstat(path)
    except OSError as error:
        raise _PrecheckError(
            f"cannot read {label} {path}: {error}"
        ) from error
    if stat.S_ISLNK(info.st_mode):
        raise _PrecheckError(
            f"{label} must not be a symbolic link: {path}"
        )
    if not stat.S_ISREG(info.st_mode):
        raise _PrecheckError(
            f"{label} must be a regular file: {path}"
        )
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise _PrecheckError(
            f"cannot read {label} {path}: {error}"
        ) from error
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise _PrecheckError(
                f"{label} must be a regular file: {path}"
            )
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            return stream.read()
    finally:
        os.close(descriptor)


def _scan_tree(root: Path) -> tuple[dict[str, Path], set[str]]:
    try:
        root_info = os.lstat(root)
    except OSError as error:
        raise _PrecheckError(
            f"cannot inspect kit directory {root}: {error}"
        ) from error
    if stat.S_ISLNK(root_info.st_mode):
        raise _PrecheckError(
            f"kit directory must not be a symbolic link: {root}"
        )
    if not stat.S_ISDIR(root_info.st_mode):
        raise _PrecheckError(f"kit directory not found: {root}")
    files: dict[str, Path] = {}
    directories: set[str] = set()

    def walk(directory: Path, prefix: str) -> None:
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda item: item.name)
        except OSError as error:
            raise _PrecheckError(
                f"cannot read kit directory {directory}: {error}"
            ) from error
        for entry in entries:
            path = Path(entry.path)
            relative = f"{prefix}/{entry.name}" if prefix else entry.name
            _validate_rel_path(relative)
            try:
                info = os.lstat(path)
            except OSError as error:
                raise _PrecheckError(
                    f"cannot inspect kit entry {relative}: {error}"
                ) from error
            if stat.S_ISLNK(info.st_mode):
                raise _PrecheckError(
                    f"symbolic link not allowed in kit: {relative}"
                )
            if stat.S_ISDIR(info.st_mode):
                directories.add(relative)
                walk(path, relative)
            elif stat.S_ISREG(info.st_mode):
                files[relative] = path
            else:
                raise _PrecheckError(
                    f"special file not allowed in kit: {relative}"
                )

    walk(root, "")
    return files, directories


def _precheck_kit(root: Path) -> None:
    if ".." in root.parts:
        raise _PrecheckError(
            f"kit directory must not contain '..': {root}"
        )
    raw = _read_regular(root / _MANIFEST_NAME, "kit manifest")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise _PrecheckError(
            f"invalid kit manifest: {error}"
        ) from error
    if not isinstance(document, dict) or set(document) != {
        "schema",
        "kit",
        "kit_version",
        "core",
        "files",
    }:
        raise _PrecheckError("kit manifest has invalid structure")
    if type(document["schema"]) is not int or document["schema"] != 1:
        raise _PrecheckError("unsupported kit manifest schema")
    if document["kit"] != _KIT_NAME:
        raise _PrecheckError("unexpected kit name")
    version = document["kit_version"]
    if not isinstance(version, str) or not version.strip():
        raise _PrecheckError("invalid kit version")
    core = document["core"]
    if not isinstance(core, dict) or set(core) != {
        "tag",
        "commit",
        "files",
        "licenses",
    }:
        raise _PrecheckError("kit manifest has invalid core metadata")
    if (
        not isinstance(core["tag"], str)
        or not isinstance(core["commit"], str)
        or len(core["commit"]) != 40
        or any(char not in "0123456789abcdef" for char in core["commit"])
        or type(core["files"]) is not int
        or core["files"] < 0
        or not isinstance(core["licenses"], list)
        or not core["licenses"]
    ):
        raise _PrecheckError("kit manifest core metadata is invalid")
    for name in core["licenses"]:
        _validate_rel_path(name)
    entries = document["files"]
    if not isinstance(entries, list) or not entries:
        raise _PrecheckError("kit manifest has no files")
    expected: dict[str, dict] = {}
    for index, entry in enumerate(entries):
        label = f"manifest files[{index}]"
        if not isinstance(entry, dict) or set(entry) != {
            "path",
            "mode",
            "size",
            "sha256",
        }:
            raise _PrecheckError(f"{label} has invalid structure")
        name = _validate_rel_path(entry["path"])
        if name in expected:
            raise _PrecheckError(f"duplicate kit path: {name}")
        mode = entry["mode"]
        if not isinstance(mode, str) or mode not in _REGULAR_MODES:
            raise _PrecheckError(f"{label} has invalid mode")
        size = entry["size"]
        if type(size) is not int or size < 0:
            raise _PrecheckError(f"{label} has invalid size")
        digest = entry["sha256"]
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise _PrecheckError(f"{label} has invalid SHA-256")
        expected[name] = entry
    files, directories = _scan_tree(root)
    actual = {
        relative: path
        for relative, path in files.items()
        if relative != _MANIFEST_NAME
    }
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing:
        raise _PrecheckError(
            "kit is missing files: " + ", ".join(missing)
        )
    if extra:
        raise _PrecheckError(
            "kit has unexpected files: " + ", ".join(extra)
        )
    expected_dirs: set[str] = set()
    for name in expected:
        parent = PurePosixPath(name).parent
        while parent != PurePosixPath("."):
            expected_dirs.add(parent.as_posix())
            parent = parent.parent
    extra_dirs = sorted(directories - expected_dirs)
    if extra_dirs:
        raise _PrecheckError(
            "kit has unexpected directories: " + ", ".join(extra_dirs)
        )
    missing_dirs = sorted(expected_dirs - directories)
    if missing_dirs:
        raise _PrecheckError(
            "kit is missing directories: " + ", ".join(missing_dirs)
        )
    for relative in sorted(expected):
        entry = expected[relative]
        path = actual[relative]
        info = os.lstat(path)
        mode = (
            "100755"
            if stat.S_IMODE(info.st_mode) & 0o111
            else "100644"
        )
        if mode != entry["mode"]:
            raise _PrecheckError(
                f"kit integrity mismatch: mode differs for {relative}"
            )
        if info.st_size != entry["size"]:
            raise _PrecheckError(
                f"kit integrity mismatch: size differs for {relative}"
            )
        data = _read_regular(path, f"kit file {relative}")
        if (
            len(data) != entry["size"]
            or hashlib.sha256(data).hexdigest() != entry["sha256"]
        ):
            raise _PrecheckError(
                f"kit integrity mismatch: content differs for {relative}"
            )
    missing_required = sorted(_REQUIRED_FILES - set(expected))
    if missing_required:
        raise _PrecheckError(
            "kit is missing required files: "
            + ", ".join(missing_required)
        )


def main(argv: list[str] | None = None) -> int:
    try:
        _precheck_kit(ROOT)
    except (_PrecheckError, OSError, ValueError) as error:
        print(
            f"coinpaper-wayland installer: error: {error}",
            file=sys.stderr,
        )
        return 1
    try:
        from coinpaper_wayland import delivery

        delivery.verify_kit(ROOT)
        from coinpaper_wayland import installer

        return installer.main(ROOT, argv)
    except KeyboardInterrupt:
        return 130
    except (
        RuntimeError,
        OSError,
        ValueError,
        SyntaxError,
        ImportError,
    ) as error:
        print(
            f"coinpaper-wayland installer: error: {error}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
