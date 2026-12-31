#!/usr/bin/env python3
"""Install a verified standalone Coinpaper Wayland kit for the current user."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import struct
import sys
from pathlib import Path, PurePosixPath

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_KIT_NAME = "coinpaper-wayland"
_MANIFEST_NAME = "manifest.json"
_MANIFEST_SCHEMA = 1
_MANIFEST_SCHEMA_V2 = 2
_MANIFEST_SCHEMA_V3 = 3
_LEGACY_ARCH = "x86_64"
_SUPPORTED_ARCHITECTURES = ("x86_64", "aarch64")
_HELPER_DIRECTORY = ".local/coinpaper-wayland"
_HELPER_PREFIX = "liblayershell_helper_"
_HELPER_SOURCE = "coinpaper_wayland/native/layershell_helper.cpp"
_REGULAR_MODES = frozenset({"100644", "100755"})
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_HELPER_BASENAME_RE = re.compile(
    re.escape(_HELPER_PREFIX) + r"[0-9a-f]{16}\.so\Z"
)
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


def _helper_elf_arch(data: bytes, relative: str) -> str:
    if len(data) < 64:
        raise _PrecheckError(
            f"invalid Layer Shell helper ELF header {relative}: "
            f"truncated ELF header: got {len(data)} bytes, need 64"
        )
    if data[:4] != b"\x7fELF":
        raise _PrecheckError(
            f"invalid Layer Shell helper ELF header {relative}: "
            "not an ELF file: bad magic"
        )
    if data[4] != 2:
        raise _PrecheckError(
            f"invalid Layer Shell helper ELF header {relative}: "
            f"not an ELF64 file: EI_CLASS={data[4]}"
        )
    if data[5] != 1:
        raise _PrecheckError(
            f"invalid Layer Shell helper ELF header {relative}: "
            f"not a little-endian ELF file: EI_DATA={data[5]}"
        )
    if data[6] != 1:
        raise _PrecheckError(
            f"invalid Layer Shell helper ELF header {relative}: "
            f"invalid ELF identification version: {data[6]}"
        )
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    e_version = struct.unpack_from("<I", data, 20)[0]
    e_ehsize = struct.unpack_from("<H", data, 52)[0]
    if e_type != 3:
        raise _PrecheckError(
            f"invalid Layer Shell helper ELF header {relative}: "
            f"helper ELF is not ET_DYN: e_type={e_type}"
        )
    if e_version != 1:
        raise _PrecheckError(
            f"invalid Layer Shell helper ELF header {relative}: "
            f"invalid ELF version: e_version={e_version}"
        )
    if e_ehsize != 64:
        raise _PrecheckError(
            f"invalid Layer Shell helper ELF header {relative}: "
            f"invalid ELF header size: e_ehsize={e_ehsize}, expected 64"
        )
    architectures = {62: "x86_64", 183: "aarch64"}
    try:
        return architectures[e_machine]
    except KeyError:
        raise _PrecheckError(
            f"invalid Layer Shell helper ELF header {relative}: "
            f"unsupported ELF machine {e_machine}; expected 62 "
            "(x86_64) or 183 (aarch64)"
        ) from None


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
    if not isinstance(document, dict):
        raise _PrecheckError("kit manifest has invalid structure")
    schema = document.get("schema")
    if type(schema) is not int or schema not in (
        _MANIFEST_SCHEMA,
        _MANIFEST_SCHEMA_V2,
        _MANIFEST_SCHEMA_V3,
    ):
        raise _PrecheckError("unsupported kit manifest schema")
    expected_keys = {
        "schema",
        "kit",
        "kit_version",
        "core",
        "files",
    }
    manifest_arch: str | None = None
    manifest_architectures: dict[str, str] | None = None
    if schema == _MANIFEST_SCHEMA_V2:
        if "arch" not in document:
            raise _PrecheckError("kit manifest schema 2 requires arch")
        arch_value = document["arch"]
        if (
            not isinstance(arch_value, str)
            or arch_value not in _SUPPORTED_ARCHITECTURES
        ):
            raise _PrecheckError(
                "kit manifest arch must be canonical x86_64 or aarch64, "
                f"got {arch_value!r}"
            )
        manifest_arch = arch_value
        expected_keys.add("arch")
    elif schema == _MANIFEST_SCHEMA_V3:
        architectures = document.get("architectures")
        if (
            not isinstance(architectures, dict)
            or set(architectures) != set(_SUPPORTED_ARCHITECTURES)
        ):
            raise _PrecheckError(
                "kit manifest schema 3 requires canonical architectures "
                "x86_64 and aarch64"
            )
        declared: dict[str, str] = {}
        for arch_name in _SUPPORTED_ARCHITECTURES:
            item = architectures[arch_name]
            if not isinstance(item, dict) or set(item) != {"helper"}:
                raise _PrecheckError(
                    f"kit manifest architectures.{arch_name} has "
                    "invalid structure"
                )
            helper_path = _validate_rel_path(item["helper"])
            parent = PurePosixPath(helper_path).parent.as_posix()
            basename = PurePosixPath(helper_path).name
            if (
                parent != f"{_HELPER_DIRECTORY}/{arch_name}"
                or not _HELPER_BASENAME_RE.fullmatch(basename)
            ):
                raise _PrecheckError(
                    f"kit manifest architectures.{arch_name} has "
                    f"noncanonical helper path: {helper_path}"
                )
            declared[arch_name] = helper_path
        manifest_architectures = declared
        expected_keys.add("architectures")
    if set(document) != expected_keys:
        raise _PrecheckError("kit manifest has invalid structure")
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
    elf_files: list[str] = []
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
        if (
            schema == _MANIFEST_SCHEMA_V3
            and data[:4] == b"\x7fELF"
        ):
            elf_files.append(relative)
    missing_required = sorted(_REQUIRED_FILES - set(expected))
    if missing_required:
        raise _PrecheckError(
            "kit is missing required files: "
            + ", ".join(missing_required)
        )
    if _HELPER_SOURCE not in expected:
        raise _PrecheckError(
            "kit is missing Layer Shell helper source: "
            f"{_HELPER_SOURCE}"
        )
    source_data = _read_regular(
        actual[_HELPER_SOURCE], "Layer Shell helper source"
    )
    helper_digest = hashlib.sha256(source_data).hexdigest()[:16]
    if schema == _MANIFEST_SCHEMA_V3:
        assert manifest_architectures is not None
        expected_helpers = {
            arch_name: (
                f"{_HELPER_DIRECTORY}/{arch_name}/"
                f"{_HELPER_PREFIX}{helper_digest}.so"
            )
            for arch_name in _SUPPORTED_ARCHITECTURES
        }
        for arch_name in _SUPPORTED_ARCHITECTURES:
            if (
                manifest_architectures[arch_name]
                != expected_helpers[arch_name]
            ):
                raise _PrecheckError(
                    f"kit manifest architectures.{arch_name} helper does "
                    "not match source digest: expected "
                    f"{expected_helpers[arch_name]}, got "
                    f"{manifest_architectures[arch_name]}"
                )
        missing_helpers = sorted(
            set(expected_helpers.values()) - set(expected)
        )
        if missing_helpers:
            raise _PrecheckError(
                "kit is missing the Layer Shell helper library: "
                + ", ".join(missing_helpers)
            )
        expected_helper_set = set(expected_helpers.values())
        for name in sorted(expected):
            if name in expected_helper_set:
                continue
            if name.startswith(f"{_HELPER_DIRECTORY}/"):
                raise _PrecheckError(
                    "kit manifest schema 3 allows only the two canonical "
                    f"architecture helpers under {_HELPER_DIRECTORY}/: "
                    f"unexpected path {name}"
                )
            if ".so" in PurePosixPath(name).name:
                raise _PrecheckError(
                    "kit manifest schema 3 allows only the two canonical "
                    "Layer Shell helper libraries; unexpected library "
                    f"path: {name}"
                )
        unexpected_elf = sorted(
            set(elf_files) - expected_helper_set
        )
        if unexpected_elf:
            raise _PrecheckError(
                "kit contains unexpected ELF binary/library files: "
                + ", ".join(unexpected_elf)
            )
        for arch_name in _SUPPORTED_ARCHITECTURES:
            relative = expected_helpers[arch_name]
            helper_data = _read_regular(
                actual[relative], f"{arch_name} Layer Shell helper"
            )
            actual_arch = _helper_elf_arch(helper_data, relative)
            if actual_arch != arch_name:
                raise _PrecheckError(
                    "Layer Shell helper architecture mismatch: "
                    f"{relative} is {actual_arch}, expected {arch_name} "
                    f"(manifest architectures.{arch_name})"
                )
        return
    expected_arch = (
        manifest_arch if schema == _MANIFEST_SCHEMA_V2 else _LEGACY_ARCH
    )
    expected_helper = (
        f"{_HELPER_DIRECTORY}/{_HELPER_PREFIX}{helper_digest}.so"
    )
    helper_candidates = sorted(
        name
        for name in expected
        if name.startswith(f"{_HELPER_DIRECTORY}/")
        and (
            PurePosixPath(name).name.startswith(_HELPER_PREFIX)
            or ".so" in PurePosixPath(name).name
        )
    )
    if not helper_candidates:
        raise _PrecheckError(
            "kit is missing the Layer Shell helper library: "
            f"expected {expected_helper}"
        )
    if expected_helper not in helper_candidates:
        raise _PrecheckError(
            "kit Layer Shell helper does not match its source digest: "
            f"expected {expected_helper} "
            f"(found {', '.join(helper_candidates)})"
        )
    unexpected_helpers = [
        name
        for name in helper_candidates
        if name != expected_helper
    ]
    if unexpected_helpers:
        raise _PrecheckError(
            "kit must contain exactly one Layer Shell helper library in "
            f"{_HELPER_DIRECTORY}: expected {expected_helper}, "
            f"unexpected {', '.join(unexpected_helpers)}"
        )
    helper_data = _read_regular(
        actual[expected_helper], "Layer Shell helper"
    )
    actual_arch = _helper_elf_arch(helper_data, expected_helper)
    if actual_arch != expected_arch:
        origin = (
            f"manifest arch {expected_arch}"
            if schema == _MANIFEST_SCHEMA_V2
            else "legacy schema 1 (x86_64)"
        )
        raise _PrecheckError(
            "Layer Shell helper architecture mismatch: "
            f"{expected_helper} is {actual_arch}, "
            f"expected {expected_arch} ({origin})"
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
