"""Manifest and integrity checks for standalone Coinpaper Wayland kits."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path, PurePosixPath
from typing import Any

from . import helper_arch

KIT_NAME = "coinpaper-wayland"
KIT_VERSION = "0.1.0"
MANIFEST_NAME = "manifest.json"
MANIFEST_SCHEMA = 1
MANIFEST_SCHEMA_V2 = 2
MANIFEST_SCHEMA_V3 = 3
LEGACY_MANIFEST_ARCH = helper_arch.ARCH_X86_64
INSTALL_METADATA_NAME = "install.json"
CORE_LOCK_NAME = "core.lock"
CORE_DIR_NAME = "core"
LAUNCHER_NAME = "coinpaper-wayland"
DESKTOP_NAME = "coinpaper-wayland.desktop"
ICON_KIT_PATH = "icons/hicolor/scalable/apps/coinpaper-wayland.svg"
HELPER_SOURCE_PATH = "coinpaper_wayland/native/layershell_helper.cpp"
HELPER_DIRECTORY = ".local/coinpaper-wayland"
HELPER_LIBRARY_PREFIX = "liblayershell_helper_"

_COMMIT_RE = re.compile(r"[0-9a-f]{40}\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_TAG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_HELPER_BASENAME_RE = re.compile(
    re.escape(HELPER_LIBRARY_PREFIX) + r"[0-9a-f]{16}\.so\Z"
)
_REGULAR_MODES = frozenset({"100644", "100755"})
_REQUIRED_KIT_FILES = frozenset(
    {
        "install.py",
        "install.sh",
        "launch.py",
        DESKTOP_NAME,
        ICON_KIT_PATH,
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        CORE_LOCK_NAME,
        "coinpaper_wayland/__init__.py",
        "coinpaper_wayland/application.py",
        "coinpaper_wayland/delivery.py",
        "coinpaper_wayland/installer.py",
    }
)


class DeliveryError(RuntimeError):
    """Raised when a delivery kit or manifest fails verification."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_rel_path(name: object) -> str:
    if not isinstance(name, str) or not name:
        raise DeliveryError(f"unsafe kit path: {name!r}")
    if any(char in name for char in ("\0", "\n", "\r", "\\")):
        raise DeliveryError(f"unsafe kit path: {name!r}")
    parts = name.split("/")
    if (
        name.startswith("/")
        or name.endswith("/")
        or any(part in ("", ".", "..") for part in parts)
        or PurePosixPath(name).as_posix() != name
    ):
        raise DeliveryError(f"unsafe kit path: {name!r}")
    return name


def read_regular_file(path: Path, label: str) -> bytes:
    path = Path(path)
    try:
        info = os.lstat(path)
    except OSError as error:
        raise DeliveryError(f"cannot read {label} {path}: {error}") from error
    if stat.S_ISLNK(info.st_mode):
        raise DeliveryError(f"{label} must not be a symbolic link: {path}")
    if not stat.S_ISREG(info.st_mode):
        raise DeliveryError(f"{label} must be a regular file: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise DeliveryError(f"cannot read {label} {path}: {error}") from error
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise DeliveryError(f"{label} must be a regular file: {path}")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            return stream.read()
    finally:
        os.close(descriptor)


def _scan_tree(root: Path) -> tuple[dict[str, Path], set[str]]:
    root = Path(root)
    try:
        root_info = os.lstat(root)
    except OSError as error:
        raise DeliveryError(f"cannot inspect kit directory {root}: {error}") from error
    if stat.S_ISLNK(root_info.st_mode):
        raise DeliveryError(f"kit directory must not be a symbolic link: {root}")
    if not stat.S_ISDIR(root_info.st_mode):
        raise DeliveryError(f"kit directory not found: {root}")
    files: dict[str, Path] = {}
    directories: set[str] = set()

    def walk(directory: Path, prefix: str) -> None:
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda item: item.name)
        except OSError as error:
            raise DeliveryError(
                f"cannot read kit directory {directory}: {error}"
            ) from error
        for entry in entries:
            path = Path(entry.path)
            relative = f"{prefix}/{entry.name}" if prefix else entry.name
            _validate_rel_path(relative)
            try:
                info = os.lstat(path)
            except OSError as error:
                raise DeliveryError(
                    f"cannot inspect kit entry {relative}: {error}"
                ) from error
            if stat.S_ISLNK(info.st_mode):
                raise DeliveryError(
                    f"symbolic link not allowed in kit: {relative}"
                )
            if stat.S_ISDIR(info.st_mode):
                directories.add(relative)
                walk(path, relative)
            elif stat.S_ISREG(info.st_mode):
                files[relative] = path
            else:
                raise DeliveryError(
                    f"special file not allowed in kit: {relative}"
                )

    walk(root, "")
    return files, directories


def build_manifest(
    kit_root: Path,
    *,
    kit_version: str = KIT_VERSION,
    schema: int = MANIFEST_SCHEMA,
    arch: str | None = None,
) -> dict[str, Any]:
    from .core import load_core_lock

    schema = _validate_manifest_schema(schema)
    if schema == MANIFEST_SCHEMA:
        if arch is not None:
            raise DeliveryError(
                "manifest schema 1 does not support the arch field"
            )
        manifest_arch: str | None = None
        manifest_architectures: dict[str, dict[str, str]] | None = None
    elif schema == MANIFEST_SCHEMA_V2:
        if arch is None:
            raise DeliveryError(
                "manifest schema 2 requires canonical arch (x86_64 or aarch64)"
            )
        manifest_arch = _validate_manifest_arch(arch)
        manifest_architectures = None
    else:
        if arch is not None:
            raise DeliveryError(
                "manifest schema 3 does not support top-level arch; "
                "use architectures"
            )
        manifest_arch = None
        manifest_architectures = None
    root = Path(kit_root)
    lock = load_core_lock(root / CORE_LOCK_NAME)
    files, _directories = _scan_tree(root)
    entries: list[dict[str, Any]] = []
    elf_paths: list[str] = []
    for relative in sorted(files):
        if relative == MANIFEST_NAME:
            continue
        path = files[relative]
        info = os.lstat(path)
        data = read_regular_file(path, f"kit file {relative}")
        if schema == MANIFEST_SCHEMA_V3 and data[:4] == b"\x7fELF":
            elf_paths.append(relative)
        entries.append(
            {
                "path": relative,
                "mode": "100755"
                if stat.S_IMODE(info.st_mode) & 0o111
                else "100644",
                "size": len(data),
                "sha256": sha256_bytes(data),
            }
        )
    if schema == MANIFEST_SCHEMA_V3:
        if HELPER_SOURCE_PATH not in files:
            raise DeliveryError(
                "kit is missing Layer Shell helper source: "
                f"{HELPER_SOURCE_PATH}"
            )
        source = read_regular_file(
            files[HELPER_SOURCE_PATH],
            "Layer Shell helper source",
        )
        expected_helpers = {
            arch_name: universal_helper_path(arch_name, source)
            for arch_name in helper_arch.SUPPORTED_ARCHITECTURES
        }
        helper_candidates = _helper_candidates(set(files))
        expected_set = set(expected_helpers.values())
        missing_helpers = sorted(expected_set - set(helper_candidates))
        extra_helpers = sorted(set(helper_candidates) - expected_set)
        if missing_helpers or extra_helpers:
            raise DeliveryError(
                "universal kit Layer Shell helpers mismatch: "
                f"missing={missing_helpers}, unexpected={extra_helpers}"
            )
        unexpected_elf = sorted(
            set(elf_paths) - expected_set
        )
        if unexpected_elf:
            raise DeliveryError(
                "universal kit contains unexpected ELF binary/library "
                "files: " + ", ".join(unexpected_elf)
            )
        manifest_architectures = {
            arch_name: {"helper": expected_helpers[arch_name]}
            for arch_name in helper_arch.SUPPORTED_ARCHITECTURES
        }
    document: dict[str, Any] = {
        "schema": schema,
        "kit": KIT_NAME,
        "kit_version": kit_version,
        "core": {
            "tag": lock.tag,
            "commit": lock.commit,
            "files": len(lock.files),
            "licenses": list(lock.licenses),
        },
        "files": entries,
    }
    if manifest_arch is not None:
        document["arch"] = manifest_arch
    if manifest_architectures is not None:
        document["architectures"] = manifest_architectures
    if schema == MANIFEST_SCHEMA_V3:
        return validate_manifest(document)
    return document


def write_manifest(
    kit_root: Path,
    manifest: dict[str, Any] | None = None,
    *,
    schema: int = MANIFEST_SCHEMA,
    arch: str | None = None,
) -> Path:
    root = Path(kit_root)
    if manifest is None:
        document = build_manifest(root, schema=schema, arch=arch)
    else:
        if schema != MANIFEST_SCHEMA or arch is not None:
            raise DeliveryError(
                "schema/arch options cannot be combined with an explicit manifest"
            )
        document = manifest
    path = root / MANIFEST_NAME
    path.write_text(
        json.dumps(
            document,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    os.chmod(path, 0o644)
    return path


def _require_exact_mapping(
    value: object, keys: set[str], label: str
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DeliveryError(f"{label} must be a JSON object")
    actual = set(value)
    if actual != keys:
        missing = sorted(keys - actual)
        extra = sorted(actual - keys)
        raise DeliveryError(
            f"{label} has invalid keys (missing={missing}, extra={extra})"
        )
    return value


def _validate_manifest_schema(schema: object) -> int:
    if type(schema) is not int or schema not in (
        MANIFEST_SCHEMA,
        MANIFEST_SCHEMA_V2,
        MANIFEST_SCHEMA_V3,
    ):
        raise DeliveryError(f"unsupported manifest schema: {schema!r}")
    return schema


def _validate_manifest_arch(arch: object) -> str:
    if (
        not isinstance(arch, str)
        or arch not in helper_arch.SUPPORTED_ARCHITECTURES
    ):
        raise DeliveryError(
            "manifest arch must be canonical x86_64 or aarch64, "
            f"got {arch!r}"
        )
    return arch


def universal_helper_path(arch: str, source_bytes: bytes) -> str:
    canonical_arch = _validate_manifest_arch(arch)
    digest = sha256_bytes(source_bytes)[:16]
    return (
        f"{HELPER_DIRECTORY}/{canonical_arch}/"
        f"{HELPER_LIBRARY_PREFIX}{digest}.so"
    )


def _helper_candidates(files: set[str]) -> list[str]:
    return sorted(
        path
        for path in files
        if path.startswith(f"{HELPER_DIRECTORY}/")
        and (
            PurePosixPath(path).name.startswith(HELPER_LIBRARY_PREFIX)
            or ".so" in PurePosixPath(path).name
        )
    )


def validate_manifest(document: object) -> dict[str, Any]:
    if not isinstance(document, dict):
        raise DeliveryError(f"{MANIFEST_NAME} must be a JSON object")
    schema = _validate_manifest_schema(document.get("schema"))
    keys = {"schema", "kit", "kit_version", "core", "files"}
    arch: str | None = None
    if schema == MANIFEST_SCHEMA_V2:
        if "arch" not in document:
            raise DeliveryError("manifest schema 2 requires arch")
        arch = _validate_manifest_arch(document["arch"])
        keys.add("arch")
    elif schema == MANIFEST_SCHEMA_V3:
        keys.add("architectures")
    data = _require_exact_mapping(
        document,
        keys,
        MANIFEST_NAME,
    )
    if data["kit"] != KIT_NAME:
        raise DeliveryError(
            f"unexpected kit name: {data['kit']!r}"
        )
    version = data["kit_version"]
    if not isinstance(version, str) or not version.strip():
        raise DeliveryError("manifest kit_version must be a non-empty string")
    core = _require_exact_mapping(
        data["core"],
        {"tag", "commit", "files", "licenses"},
        "manifest core",
    )
    tag = core["tag"]
    if not isinstance(tag, str) or not _TAG_RE.fullmatch(tag):
        raise DeliveryError(f"invalid manifest core tag: {tag!r}")
    commit = core["commit"]
    if not isinstance(commit, str) or not _COMMIT_RE.fullmatch(commit):
        raise DeliveryError(
            f"invalid manifest core commit: {commit!r}"
        )
    core_files = core["files"]
    if type(core_files) is not int or core_files < 0:
        raise DeliveryError("invalid manifest core file count")
    licenses = core["licenses"]
    if not isinstance(licenses, list) or not licenses:
        raise DeliveryError("manifest core licenses must be a non-empty list")
    seen_licenses: set[str] = set()
    for value in licenses:
        name = _validate_rel_path(value)
        if name in seen_licenses:
            raise DeliveryError(f"duplicate manifest license path: {name}")
        seen_licenses.add(name)
    files_value = data["files"]
    if not isinstance(files_value, list) or not files_value:
        raise DeliveryError("manifest files must be a non-empty list")
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, value in enumerate(files_value):
        label = f"manifest files[{index}]"
        entry = _require_exact_mapping(
            value,
            {"path", "mode", "size", "sha256"},
            label,
        )
        name = _validate_rel_path(entry["path"])
        if name in seen:
            raise DeliveryError(f"duplicate manifest file path: {name}")
        seen.add(name)
        mode = entry["mode"]
        if not isinstance(mode, str) or mode not in _REGULAR_MODES:
            raise DeliveryError(
                f"{label} mode must be a regular Git file mode, got {mode!r}"
            )
        size = entry["size"]
        if type(size) is not int or size < 0:
            raise DeliveryError(
                f"{label} size must be a non-negative integer, got {size!r}"
            )
        digest = entry["sha256"]
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise DeliveryError(
                f"{label} sha256 must be a lowercase SHA-256 digest"
            )
        entries.append(
            {
                "path": name,
                "mode": mode,
                "size": size,
                "sha256": digest,
            }
        )
    architectures: dict[str, dict[str, str]] | None = None
    if schema == MANIFEST_SCHEMA_V3:
        arch_map = _require_exact_mapping(
            data["architectures"],
            set(helper_arch.SUPPORTED_ARCHITECTURES),
            "manifest architectures",
        )
        declared_helpers: dict[str, dict[str, str]] = {}
        for arch_name in helper_arch.SUPPORTED_ARCHITECTURES:
            item = _require_exact_mapping(
                arch_map[arch_name],
                {"helper"},
                f"manifest architectures.{arch_name}",
            )
            helper_path = _validate_rel_path(item["helper"])
            parent = PurePosixPath(helper_path).parent.as_posix()
            basename = PurePosixPath(helper_path).name
            expected_parent = f"{HELPER_DIRECTORY}/{arch_name}"
            if (
                parent != expected_parent
                or not _HELPER_BASENAME_RE.fullmatch(basename)
            ):
                raise DeliveryError(
                    f"manifest architectures.{arch_name}.helper must be "
                    f"a canonical helper path under {expected_parent}/: "
                    f"{helper_path!r}"
                )
            declared_helpers[arch_name] = {"helper": helper_path}
        expected_helper_paths = {
            declared_helpers[arch_name]["helper"]
            for arch_name in helper_arch.SUPPORTED_ARCHITECTURES
        }
        missing_helpers = sorted(expected_helper_paths - seen)
        if missing_helpers:
            raise DeliveryError(
                "manifest schema 3 is missing helper entries: "
                + ", ".join(missing_helpers)
            )
        for path in sorted(seen):
            if path in expected_helper_paths:
                continue
            if path.startswith(f"{HELPER_DIRECTORY}/"):
                raise DeliveryError(
                    "manifest schema 3 allows only the two canonical "
                    f"architecture helpers under {HELPER_DIRECTORY}/: "
                    f"unexpected path {path}"
                )
            if ".so" in PurePosixPath(path).name:
                raise DeliveryError(
                    "manifest schema 3 allows only the two canonical "
                    "Layer Shell helper libraries; unexpected library "
                    f"path: {path}"
                )
        architectures = declared_helpers
    result: dict[str, Any] = {
        "schema": schema,
        "kit": KIT_NAME,
        "kit_version": version,
        "core": {
            "tag": tag,
            "commit": commit,
            "files": core_files,
            "licenses": list(licenses),
        },
        "files": entries,
    }
    if arch is not None:
        result["arch"] = arch
    if architectures is not None:
        result["architectures"] = architectures
    return result


def load_manifest(manifest_path: Path) -> dict[str, Any]:
    path = Path(manifest_path)
    raw = read_regular_file(path, "kit manifest")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DeliveryError(
            f"invalid kit manifest {path}: {error}"
        ) from error
    return validate_manifest(document)


def build_installed_manifest(
    manifest: dict[str, Any],
    arch: str | None = None,
) -> dict[str, Any]:
    """Return the schema 2 installed manifest for one selected architecture."""
    validated = validate_manifest(manifest)
    schema = validated["schema"]
    if arch is None:
        if schema == MANIFEST_SCHEMA_V3:
            raise DeliveryError(
                "manifest schema 3 requires an explicit installation arch"
            )
        selected_arch = validated.get("arch", LEGACY_MANIFEST_ARCH)
    else:
        selected_arch = _validate_manifest_arch(arch)
    if schema == MANIFEST_SCHEMA_V3:
        helper_paths = {
            arch_name: entry["helper"]
            for arch_name, entry in validated["architectures"].items()
        }
        selected_helper = helper_paths[selected_arch]
        installed_helper = (
            f"{HELPER_DIRECTORY}/{PurePosixPath(selected_helper).name}"
        )
        installed_files: list[dict[str, Any]] = []
        for entry in validated["files"]:
            if entry["path"] in set(helper_paths.values()):
                if entry["path"] == selected_helper:
                    installed_files.append(
                        {
                            "path": installed_helper,
                            "mode": entry["mode"],
                            "size": entry["size"],
                            "sha256": entry["sha256"],
                        }
                    )
                continue
            installed_files.append(dict(entry))
        result = {
            "schema": MANIFEST_SCHEMA_V2,
            "kit": validated["kit"],
            "kit_version": validated["kit_version"],
            "arch": selected_arch,
            "core": {
                "tag": validated["core"]["tag"],
                "commit": validated["core"]["commit"],
                "files": validated["core"]["files"],
                "licenses": list(validated["core"]["licenses"]),
            },
            "files": installed_files,
        }
        return validate_manifest(result)
    if schema == MANIFEST_SCHEMA_V2:
        if selected_arch != validated["arch"]:
            raise DeliveryError(
                "manifest schema 2 architecture mismatch: "
                f"selected {selected_arch}, manifest requires "
                f"{validated['arch']}"
            )
        return {
            "schema": MANIFEST_SCHEMA_V2,
            "kit": validated["kit"],
            "kit_version": validated["kit_version"],
            "arch": validated["arch"],
            "core": {
                "tag": validated["core"]["tag"],
                "commit": validated["core"]["commit"],
                "files": validated["core"]["files"],
                "licenses": list(validated["core"]["licenses"]),
            },
            "files": [dict(entry) for entry in validated["files"]],
        }
    if selected_arch != LEGACY_MANIFEST_ARCH:
        raise DeliveryError(
            "manifest schema 1 is legacy x86_64 and cannot be installed "
            f"for {selected_arch}"
        )
    result = {
        "schema": MANIFEST_SCHEMA_V2,
        "kit": validated["kit"],
        "kit_version": validated["kit_version"],
        "arch": LEGACY_MANIFEST_ARCH,
        "core": {
            "tag": validated["core"]["tag"],
            "commit": validated["core"]["commit"],
            "files": validated["core"]["files"],
            "licenses": list(validated["core"]["licenses"]),
        },
        "files": [dict(entry) for entry in validated["files"]],
    }
    return validate_manifest(result)


def _verify_kit_helper(root: Path, manifest: dict[str, Any]) -> None:
    """Verify source-hash helper paths and helper ELF architecture(s)."""
    files = {entry["path"] for entry in manifest["files"]}
    if HELPER_SOURCE_PATH not in files:
        raise DeliveryError(
            "kit is missing Layer Shell helper source: "
            f"{HELPER_SOURCE_PATH}"
        )
    source = read_regular_file(
        root / HELPER_SOURCE_PATH,
        "Layer Shell helper source",
    )
    digest = sha256_bytes(source)[:16]
    if manifest["schema"] == MANIFEST_SCHEMA_V3:
        expected_helpers = {
            arch_name: (
                f"{HELPER_DIRECTORY}/{arch_name}/"
                f"{HELPER_LIBRARY_PREFIX}{digest}.so"
            )
            for arch_name in helper_arch.SUPPORTED_ARCHITECTURES
        }
        declared_helpers = {
            arch_name: manifest["architectures"][arch_name]["helper"]
            for arch_name in helper_arch.SUPPORTED_ARCHITECTURES
        }
        for arch_name in helper_arch.SUPPORTED_ARCHITECTURES:
            if declared_helpers[arch_name] != expected_helpers[arch_name]:
                raise DeliveryError(
                    f"kit Layer Shell helper for {arch_name} does not "
                    "match its source digest: expected "
                    f"{expected_helpers[arch_name]} "
                    f"(found {declared_helpers[arch_name]})"
                )
        helper_candidates = _helper_candidates(files)
        expected_set = set(expected_helpers.values())
        if set(helper_candidates) != expected_set:
            missing_helpers = sorted(
                expected_set - set(helper_candidates)
            )
            extra_helpers = sorted(
                set(helper_candidates) - expected_set
            )
            raise DeliveryError(
                "kit must contain exactly the two universal Layer Shell "
                f"helper libraries in {HELPER_DIRECTORY}: "
                f"missing={missing_helpers}, "
                f"unexpected={extra_helpers}"
            )
        for arch_name in helper_arch.SUPPORTED_ARCHITECTURES:
            relative = expected_helpers[arch_name]
            helper_data = read_regular_file(
                root / relative,
                f"{arch_name} Layer Shell helper",
            )
            try:
                actual_arch = helper_arch.elf_arch(helper_data)
            except helper_arch.HelperArchError as error:
                raise DeliveryError(
                    f"invalid {arch_name} Layer Shell helper ELF header "
                    f"{relative}: {error}"
                ) from error
            if actual_arch != arch_name:
                raise DeliveryError(
                    "Layer Shell helper architecture mismatch: "
                    f"{relative} is {actual_arch}, expected {arch_name} "
                    f"(manifest architectures.{arch_name})"
                )
        return
    expected_helper = (
        f"{HELPER_DIRECTORY}/{HELPER_LIBRARY_PREFIX}{digest}.so"
    )
    helper_candidates = _helper_candidates(files)
    if not helper_candidates:
        raise DeliveryError(
            "kit is missing the Layer Shell helper library: "
            f"expected {expected_helper}"
        )
    if expected_helper not in helper_candidates:
        raise DeliveryError(
            "kit Layer Shell helper does not match its source digest: "
            f"expected {expected_helper} "
            f"(found {', '.join(helper_candidates)})"
        )
    unexpected = [
        path for path in helper_candidates if path != expected_helper
    ]
    if unexpected:
        raise DeliveryError(
            "kit must contain exactly one Layer Shell helper library in "
            f"{HELPER_DIRECTORY}: expected {expected_helper}, "
            f"unexpected {', '.join(unexpected)}"
        )
    expected_arch = (
        manifest["arch"]
        if manifest["schema"] == MANIFEST_SCHEMA_V2
        else LEGACY_MANIFEST_ARCH
    )
    helper_data = read_regular_file(
        root / expected_helper,
        "Layer Shell helper",
    )
    try:
        actual_arch = helper_arch.elf_arch(helper_data)
    except helper_arch.HelperArchError as error:
        raise DeliveryError(
            f"invalid Layer Shell helper ELF header "
            f"{expected_helper}: {error}"
        ) from error
    try:
        helper_arch.verify_arch(actual_arch, expected_arch)
    except helper_arch.HelperArchError as error:
        origin = (
            f"manifest arch {expected_arch}"
            if manifest["schema"] == MANIFEST_SCHEMA_V2
            else "legacy schema 1 (x86_64)"
        )
        raise DeliveryError(
            "Layer Shell helper architecture mismatch: "
            f"{expected_helper} is {actual_arch}, "
            f"expected {expected_arch} ({origin})"
        ) from error


def verify_kit(
    kit_root: Path,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Verify every kit file, required content and the bundled Core runtime."""
    root = Path(kit_root)
    if ".." in root.parts:
        raise DeliveryError(
            f"kit directory must not contain '..': {root}"
        )
    manifest_file = (
        Path(manifest_path)
        if manifest_path is not None
        else root / MANIFEST_NAME
    )
    manifest = load_manifest(manifest_file)
    files, directories = _scan_tree(root)
    actual = {
        relative: path
        for relative, path in files.items()
        if relative != MANIFEST_NAME
    }
    expected = {entry["path"]: entry for entry in manifest["files"]}
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing:
        raise DeliveryError(
            "kit is missing files: " + ", ".join(missing)
        )
    if extra:
        raise DeliveryError(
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
        raise DeliveryError(
            "kit has unexpected directories: " + ", ".join(extra_dirs)
        )
    missing_dirs = sorted(expected_dirs - directories)
    if missing_dirs:
        raise DeliveryError(
            "kit is missing directories: " + ", ".join(missing_dirs)
        )
    allowed_helpers = (
        {
            entry["helper"]
            for entry in manifest["architectures"].values()
        }
        if manifest["schema"] == MANIFEST_SCHEMA_V3
        else set()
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
            raise DeliveryError(
                f"kit integrity mismatch: mode differs for {relative}"
            )
        if info.st_size != entry["size"]:
            raise DeliveryError(
                f"kit integrity mismatch: size differs for {relative}"
            )
        data = read_regular_file(path, f"kit file {relative}")
        if (
            len(data) != entry["size"]
            or sha256_bytes(data) != entry["sha256"]
        ):
            raise DeliveryError(
                f"kit integrity mismatch: content differs for {relative}"
            )
        if (
            manifest["schema"] == MANIFEST_SCHEMA_V3
            and relative not in allowed_helpers
            and data[:4] == b"\x7fELF"
        ):
            raise DeliveryError(
                "schema 3 kit contains unexpected ELF binary/library "
                f"file: {relative}"
            )
    missing_required = sorted(_REQUIRED_KIT_FILES - set(expected))
    if missing_required:
        raise DeliveryError(
            "kit is missing required files: "
            + ", ".join(missing_required)
        )
    _verify_kit_helper(root, manifest)

    from .core import (
        CORE_COMMIT,
        CORE_TAG,
        load_core_lock,
        verify_exported_runtime,
    )

    lock_path = root / CORE_LOCK_NAME
    lock = load_core_lock(lock_path)
    if (lock.tag, lock.commit) != (CORE_TAG, CORE_COMMIT):
        raise DeliveryError(
            "bundled core.lock does not match pinned Core "
            f"{CORE_TAG} {CORE_COMMIT}"
        )
    core = manifest["core"]
    if (
        core["tag"] != lock.tag
        or core["commit"] != lock.commit
        or core["files"] != len(lock.files)
        or tuple(core["licenses"]) != lock.licenses
    ):
        raise DeliveryError(
            "manifest core metadata does not match bundled core.lock"
        )
    verify_exported_runtime(root / CORE_DIR_NAME, lock_path=lock_path)
    return manifest
