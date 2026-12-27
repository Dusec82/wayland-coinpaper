"""Manifest, profile and integrity checks for standalone live kits."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .core import (
    CORE_COMMIT,
    CORE_TAG,
    LICENSE_AND_ATTRIBUTION_PATHS,
    W3_CORE_COMMIT,
    W3_CORE_TAG,
    CoreExportError,
    export_core,
    load_core_lock,
)

W3_KIT_VERSION = "w3-live-4"
W65_KIT_VERSION = "w6.5-live-1"
KIT_MANIFEST_SCHEMA = 1
KIT_MANIFEST_NAME = "manifest.json"
KIT_METADATA_NAME = "kit.json"
CORE_MANIFEST_NAME = "core-manifest.json"
CORE_LOCK_NAME = "core.lock"
CORE_DIR_NAME = "core"
_REGULAR_MODES = frozenset({"100644", "100755"})
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_PATH_RE = re.compile(r"[A-Za-z0-9._/-]+\Z")
_RUNTIME_PREFIXES = (".local/", "results/")


@dataclass(frozen=True)
class KitProfile:
    name: str
    core_tag: str
    core_commit: str
    require_manifest: bool


W3_KIT_PROFILE = KitProfile(
    W3_KIT_VERSION,
    W3_CORE_TAG,
    W3_CORE_COMMIT,
    False,
)
W65_KIT_PROFILE = KitProfile(
    W65_KIT_VERSION,
    CORE_TAG,
    CORE_COMMIT,
    True,
)
KIT_PROFILES = {
    W3_KIT_PROFILE.name: W3_KIT_PROFILE,
    W65_KIT_PROFILE.name: W65_KIT_PROFILE,
}
DEFAULT_KIT_PROFILE = W3_KIT_PROFILE

_REQUIRED_COMMON_FILES = frozenset(
    {
        "run-live-check.sh",
        "README.md",
        "README.ru.md",
        KIT_METADATA_NAME,
        "fixtures/btc_24h.json",
        "coinpaper_wayland/__init__.py",
        "coinpaper_wayland/live_check.py",
        "coinpaper_wayland/core.py",
        "coinpaper_wayland/engine.py",
        "coinpaper_wayland/adapters/layer_shell.py",
        "coinpaper_wayland/native/layershell_helper.cpp",
        f"{CORE_DIR_NAME}/{CORE_MANIFEST_NAME}",
    }
)
_REQUIRED_W65_FILES = _REQUIRED_COMMON_FILES | {
    KIT_MANIFEST_NAME,
    CORE_LOCK_NAME,
    "coinpaper_wayland/live_kit.py",
}


class LiveKitError(RuntimeError):
    """Raised when a live kit fails metadata or integrity verification."""


def load_profile(name: str | None = None) -> KitProfile:
    key = DEFAULT_KIT_PROFILE.name if name is None else name
    profile = KIT_PROFILES.get(key)
    if profile is None:
        raise LiveKitError(f"unknown live kit profile: {key!r}")
    return profile


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_rel_path(name: object) -> str:
    if (
        not isinstance(name, str)
        or not name
        or not _PATH_RE.fullmatch(name)
        or name.startswith("/")
        or name.endswith("/")
    ):
        raise LiveKitError(f"unsafe live kit path: {name!r}")
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise LiveKitError(f"unsafe live kit path: {name!r}")
    if PurePosixPath(name).as_posix() != name:
        raise LiveKitError(f"unsafe live kit path: {name!r}")
    return name


def _validate_sha256(value: object, label: str) -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise LiveKitError(f"invalid SHA-256 in {label}")
    return value


def _read_regular(path: Path, label: str) -> bytes:
    path = Path(path)
    try:
        info = os.lstat(path)
    except OSError as error:
        raise LiveKitError(f"cannot read {label} {path}: {error}") from error
    if stat.S_ISLNK(info.st_mode):
        raise LiveKitError(f"{label} must not be a symbolic link: {path}")
    if not stat.S_ISREG(info.st_mode):
        raise LiveKitError(f"{label} must be a regular file: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise LiveKitError(f"cannot read {label} {path}: {error}") from error
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise LiveKitError(f"{label} must be a regular file: {path}")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            return stream.read()
    finally:
        os.close(descriptor)


def _scan_tree(
    root: Path,
    label: str,
    *,
    allow_runtime_paths: bool = False,
) -> tuple[dict[str, Path], set[str]]:
    root = Path(root)
    try:
        root_info = os.lstat(root)
    except OSError as error:
        raise LiveKitError(
            f"cannot inspect {label} directory {root}: {error}"
        ) from error
    if stat.S_ISLNK(root_info.st_mode):
        raise LiveKitError(f"{label} directory must not be a symlink: {root}")
    if not stat.S_ISDIR(root_info.st_mode):
        raise LiveKitError(f"{label} directory not found: {root}")
    files: dict[str, Path] = {}
    directories: set[str] = set()

    def walk(directory: Path, prefix: str) -> None:
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda item: item.name)
        except OSError as error:
            raise LiveKitError(
                f"cannot read {label} directory {directory}: {error}"
            ) from error
        for entry in entries:
            relative = f"{prefix}/{entry.name}" if prefix else entry.name
            if allow_runtime_paths and (
                relative == ".local"
                or relative == "results"
                or relative.startswith(_RUNTIME_PREFIXES)
            ):
                continue
            _validate_rel_path(relative)
            path = Path(entry.path)
            try:
                info = os.lstat(path)
            except OSError as error:
                raise LiveKitError(
                    f"cannot inspect {label} entry {relative}: {error}"
                ) from error
            if stat.S_ISLNK(info.st_mode):
                raise LiveKitError(
                    f"symbolic link not allowed in {label}: {relative}"
                )
            if stat.S_ISDIR(info.st_mode):
                directories.add(relative)
                walk(path, relative)
            elif stat.S_ISREG(info.st_mode):
                files[relative] = path
            else:
                raise LiveKitError(
                    f"special file not allowed in {label}: {relative}"
                )

    walk(root, "")
    return files, directories


def _require_exact_mapping(
    value: object,
    keys: set[str],
    label: str,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise LiveKitError(f"{label} must be a JSON object")
    actual = set(value)
    if actual != keys:
        missing = sorted(keys - actual)
        extra = sorted(actual - keys)
        raise LiveKitError(
            f"{label} has invalid keys (missing={missing}, extra={extra})"
        )
    return value


def write_core_manifest(
    core_dir: Path,
    *,
    tag: str,
    commit: str,
    lock: Any | None = None,
) -> dict[str, Any]:
    """Write core-manifest.json and verify the export against core.lock."""
    core_dir = Path(core_dir)
    files, _directories = _scan_tree(core_dir, "Core export")
    files.pop(CORE_MANIFEST_NAME, None)
    if lock is not None:
        if (lock.tag, lock.commit) != (tag, commit):
            raise LiveKitError(
                "core.lock tag/commit does not match the requested Core pin"
            )
        expected = {spec.path: spec for spec in lock.files}
        if set(files) != set(expected):
            raise LiveKitError(
                "exported Core file set differs from core.lock"
            )
        for name, spec in expected.items():
            path = files[name]
            info = os.lstat(path)
            mode = (
                "100755"
                if stat.S_IMODE(info.st_mode) & 0o111
                else "100644"
            )
            data = _read_regular(path, f"Core runtime file {name}")
            if (
                mode != spec.mode
                or len(data) != spec.size
                or sha256_bytes(data) != spec.sha256
            ):
                raise LiveKitError(
                    f"exported Core file differs from core.lock: {name}"
                )
    manifest_files = {
        name: sha256_file(path) for name, path in sorted(files.items())
    }
    manifest = {
        "tag": tag,
        "commit": commit,
        "files": manifest_files,
    }
    (core_dir / CORE_MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(core_dir / CORE_MANIFEST_NAME, 0o644)
    return manifest


def verify_core_export(
    core_dir: Path,
    profile: KitProfile,
    *,
    lock_path: Path | None = None,
) -> dict[str, Any]:
    core_dir = Path(core_dir)
    manifest_path = core_dir / CORE_MANIFEST_NAME
    raw = _read_regular(manifest_path, "Core manifest")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LiveKitError(f"invalid Core manifest {manifest_path}: {error}") from error
    manifest = _require_exact_mapping(
        document, {"tag", "commit", "files"}, "Core manifest"
    )
    if (
        manifest["tag"] != profile.core_tag
        or manifest["commit"] != profile.core_commit
    ):
        raise LiveKitError(
            "Core manifest pin mismatch: "
            f"{manifest['tag']} {manifest['commit']} != "
            f"{profile.core_tag} {profile.core_commit}"
        )
    files = manifest["files"]
    if not isinstance(files, dict) or not files:
        raise LiveKitError("Core manifest files must be a non-empty object")
    expected: dict[str, str] = {}
    for name, digest in files.items():
        _validate_rel_path(name)
        expected[name] = _validate_sha256(digest, f"Core manifest {name}")
    actual_files, actual_directories = _scan_tree(core_dir, "Core export")
    actual_files.pop(CORE_MANIFEST_NAME, None)
    expected_directories: set[str] = set()
    for name in expected:
        parent = PurePosixPath(name).parent
        while parent != PurePosixPath("."):
            expected_directories.add(parent.as_posix())
            parent = parent.parent
    extra_directories = sorted(actual_directories - expected_directories)
    if extra_directories:
        raise LiveKitError(
            "Core export has unexpected directories: "
            + ", ".join(extra_directories)
        )
    missing = sorted(set(expected) - set(actual_files))
    extra = sorted(set(actual_files) - set(expected))
    if missing:
        raise LiveKitError("Core export is missing files: " + ", ".join(missing))
    if extra:
        raise LiveKitError("Core export has unexpected files: " + ", ".join(extra))
    for name, digest in expected.items():
        data = _read_regular(actual_files[name], f"Core runtime file {name}")
        if sha256_bytes(data) != digest:
            raise LiveKitError(f"Core runtime file hash mismatch: {name}")
    for required in LICENSE_AND_ATTRIBUTION_PATHS:
        if required not in expected:
            raise LiveKitError(
                f"Core export is missing license/attribution file: {required}"
            )
    if profile.require_manifest:
        if lock_path is None:
            raise LiveKitError("kit core.lock is required for this profile")
        lock = load_core_lock(Path(lock_path))
        if (lock.tag, lock.commit) != (profile.core_tag, profile.core_commit):
            raise LiveKitError(
                "core.lock tag/commit does not match the profile pin"
            )
        lock_files = {spec.path: spec for spec in lock.files}
        if set(lock_files) != set(expected):
            raise LiveKitError("Core manifest file set differs from core.lock")
        for name, spec in lock_files.items():
            path = actual_files[name]
            info = os.lstat(path)
            mode = (
                "100755"
                if stat.S_IMODE(info.st_mode) & 0o111
                else "100644"
            )
            data = _read_regular(path, f"Core runtime file {name}")
            if (
                mode != spec.mode
                or len(data) != spec.size
                or sha256_bytes(data) != spec.sha256
            ):
                raise LiveKitError(
                    f"Core runtime file differs from core.lock: {name}"
                )
        if tuple(lock.licenses) != tuple(
            name for name in lock.licenses if name in expected
        ):
            raise LiveKitError("core.lock license list is inconsistent")
    return manifest


def verify_kit_metadata(
    kit_root: Path,
    profile: KitProfile,
    *,
    target: str | None = None,
) -> dict[str, Any]:
    kit_root = Path(kit_root)
    raw = _read_regular(kit_root / KIT_METADATA_NAME, "kit metadata")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LiveKitError(f"invalid kit.json: {error}") from error
    metadata = _require_exact_mapping(
        document,
        {
            "name",
            "target",
            "kit_version",
            "built_at",
            "core",
            "engine_sha256",
            "fixture_sha256",
        },
        "kit.json",
    )
    name = metadata["name"]
    if not isinstance(name, str) or not name:
        raise LiveKitError("kit.json name must be a non-empty string")
    if metadata["target"] not in ("hyprland", "niri"):
        raise LiveKitError(f"invalid kit.json target: {metadata['target']!r}")
    if target is not None and metadata["target"] != target:
        raise LiveKitError(
            f"kit target mismatch: {metadata['target']} != {target}"
        )
    if metadata["kit_version"] != profile.name:
        raise LiveKitError(
            f"kit version mismatch: {metadata['kit_version']} != {profile.name}"
        )
    if (
        not isinstance(metadata["built_at"], str)
        or not metadata["built_at"]
    ):
        raise LiveKitError("kit.json built_at must be a non-empty string")
    core = _require_exact_mapping(
        metadata["core"], {"tag", "commit", "files"}, "kit.json core"
    )
    if (
        core["tag"] != profile.core_tag
        or core["commit"] != profile.core_commit
        or type(core["files"]) is not int
        or core["files"] <= 0
    ):
        raise LiveKitError("kit.json Core pin is inconsistent with profile")
    engine = _read_regular(
        kit_root / "coinpaper_wayland" / "engine.py",
        "kit engine",
    )
    if sha256_bytes(engine) != _validate_sha256(
        metadata["engine_sha256"], "kit.json engine_sha256"
    ):
        raise LiveKitError("kit engine_sha256 mismatch")
    fixture = _read_regular(
        kit_root / "fixtures" / "btc_24h.json",
        "kit fixture",
    )
    if sha256_bytes(fixture) != _validate_sha256(
        metadata["fixture_sha256"], "kit.json fixture_sha256"
    ):
        raise LiveKitError("kit fixture_sha256 mismatch")
    return metadata


def build_tree_manifest(
    kit_root: Path,
    *,
    kit_name: str,
    profile: KitProfile,
    lock: Any,
) -> dict[str, Any]:
    kit_root = Path(kit_root)
    metadata = verify_kit_metadata(kit_root, profile)
    if metadata["name"] != kit_name:
        raise LiveKitError(
            f"kit.json name mismatch: {metadata['name']} != {kit_name}"
        )
    if (lock.tag, lock.commit) != (profile.core_tag, profile.core_commit):
        raise LiveKitError("core.lock pin mismatch while building manifest")
    files, _directories = _scan_tree(kit_root, "live kit")
    entries: list[dict[str, Any]] = []
    for relative in sorted(files):
        if relative == KIT_MANIFEST_NAME:
            continue
        path = files[relative]
        info = os.lstat(path)
        data = _read_regular(path, f"kit file {relative}")
        entries.append(
            {
                "path": relative,
                "mode": (
                    "100755"
                    if stat.S_IMODE(info.st_mode) & 0o111
                    else "100644"
                ),
                "size": len(data),
                "sha256": sha256_bytes(data),
            }
        )
    return {
        "schema": KIT_MANIFEST_SCHEMA,
        "kit": kit_name,
        "kit_version": profile.name,
        "core": {
            "tag": profile.core_tag,
            "commit": profile.core_commit,
            "files": len(lock.files),
            "licenses": list(lock.licenses),
        },
        "files": entries,
    }


def write_tree_manifest(kit_root: Path, document: dict[str, Any]) -> Path:
    validate_tree_manifest(document)
    path = Path(kit_root) / KIT_MANIFEST_NAME
    path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    os.chmod(path, 0o644)
    return path


def validate_tree_manifest(document: object) -> dict[str, Any]:
    data = _require_exact_mapping(
        document,
        {"schema", "kit", "kit_version", "core", "files"},
        KIT_MANIFEST_NAME,
    )
    if type(data["schema"]) is not int or data["schema"] != KIT_MANIFEST_SCHEMA:
        raise LiveKitError(
            f"unsupported live kit manifest schema: {data['schema']!r}"
        )
    if not isinstance(data["kit"], str) or not data["kit"]:
        raise LiveKitError("live kit manifest kit must be a non-empty string")
    version = data["kit_version"]
    profile = KIT_PROFILES.get(version) if isinstance(version, str) else None
    if profile is None:
        raise LiveKitError(f"unknown live kit version: {version!r}")
    core = _require_exact_mapping(
        data["core"],
        {"tag", "commit", "files", "licenses"},
        "live kit manifest core",
    )
    if (
        core["tag"] != profile.core_tag
        or core["commit"] != profile.core_commit
        or type(core["files"]) is not int
        or core["files"] <= 0
    ):
        raise LiveKitError("live kit manifest core pin mismatch")
    licenses = core["licenses"]
    if not isinstance(licenses, list) or not licenses:
        raise LiveKitError("live kit manifest licenses must be non-empty")
    seen_licenses: set[str] = set()
    for license_name in licenses:
        _validate_rel_path(license_name)
        if license_name in seen_licenses:
            raise LiveKitError(
                f"duplicate live kit manifest license: {license_name}"
            )
        seen_licenses.add(license_name)
    files = data["files"]
    if not isinstance(files, list) or not files:
        raise LiveKitError("live kit manifest files must be a non-empty list")
    seen: set[str] = set()
    normalized_entries: list[dict[str, Any]] = []
    for index, entry in enumerate(files):
        label = f"live kit manifest files[{index}]"
        item = _require_exact_mapping(
            entry, {"path", "mode", "size", "sha256"}, label
        )
        rel = _validate_rel_path(item["path"])
        if rel in seen:
            raise LiveKitError(f"duplicate live kit manifest path: {rel}")
        seen.add(rel)
        mode = item["mode"]
        if mode not in _REGULAR_MODES:
            raise LiveKitError(f"{label} has invalid mode: {mode!r}")
        size = item["size"]
        if type(size) is not int or size < 0:
            raise LiveKitError(f"{label} has invalid size")
        digest = _validate_sha256(item["sha256"], label)
        normalized_entries.append(
            {"path": rel, "mode": mode, "size": size, "sha256": digest}
        )
    return {
        "schema": KIT_MANIFEST_SCHEMA,
        "kit": data["kit"],
        "kit_version": version,
        "core": {
            "tag": core["tag"],
            "commit": core["commit"],
            "files": core["files"],
            "licenses": list(licenses),
        },
        "files": normalized_entries,
    }


def _verify_tree_manifest(
    kit_root: Path,
    profile: KitProfile,
    *,
    allow_runtime_paths: bool = False,
) -> dict[str, Any]:
    kit_root = Path(kit_root)
    raw = _read_regular(kit_root / KIT_MANIFEST_NAME, "live kit manifest")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LiveKitError(f"invalid live kit manifest: {error}") from error
    manifest = validate_tree_manifest(document)
    if manifest["kit_version"] != profile.name:
        raise LiveKitError(
            f"live kit manifest version mismatch: "
            f"{manifest['kit_version']} != {profile.name}"
        )
    metadata = verify_kit_metadata(kit_root, profile)
    if manifest["kit"] != metadata["name"]:
        raise LiveKitError("live kit manifest name mismatch with kit.json")
    files, directories = _scan_tree(
        kit_root,
        "live kit",
        allow_runtime_paths=allow_runtime_paths,
    )
    actual = {
        relative: path
        for relative, path in files.items()
        if relative != KIT_MANIFEST_NAME
    }
    expected = {entry["path"]: entry for entry in manifest["files"]}
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing:
        raise LiveKitError(
            "live kit is missing files: " + ", ".join(missing)
        )
    if extra:
        raise LiveKitError(
            "live kit has unexpected files: " + ", ".join(extra)
        )
    expected_dirs: set[str] = set()
    for name in expected:
        parent = PurePosixPath(name).parent
        while parent != PurePosixPath("."):
            expected_dirs.add(parent.as_posix())
            parent = parent.parent
    extra_dirs = sorted(directories - expected_dirs)
    if extra_dirs:
        raise LiveKitError(
            "live kit has unexpected directories: " + ", ".join(extra_dirs)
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
            raise LiveKitError(
                f"live kit mode mismatch: {relative}"
            )
        data = _read_regular(path, f"live kit file {relative}")
        if len(data) != entry["size"] or sha256_bytes(data) != entry["sha256"]:
            raise LiveKitError(
                f"live kit content mismatch: {relative}"
            )
    lock_path = kit_root / CORE_LOCK_NAME
    if profile.require_manifest:
        lock = load_core_lock(lock_path)
        if (
            lock.tag != manifest["core"]["tag"]
            or lock.commit != manifest["core"]["commit"]
            or len(lock.files) != manifest["core"]["files"]
            or tuple(lock.licenses) != tuple(manifest["core"]["licenses"])
        ):
            raise LiveKitError(
                "live kit manifest core metadata differs from core.lock"
            )
    else:
        lock = None
    verify_core_export(
        kit_root / CORE_DIR_NAME,
        profile,
        lock_path=lock_path if profile.require_manifest else None,
    )
    required = (
        _REQUIRED_W65_FILES if profile.require_manifest else _REQUIRED_COMMON_FILES
    )
    present = set(expected) | {KIT_MANIFEST_NAME}
    missing_required = sorted(required - present)
    if missing_required:
        raise LiveKitError(
            "live kit is missing required files: "
            + ", ".join(missing_required)
        )
    return manifest


def verify_live_kit_tree(
    kit_root: Path,
    profile: KitProfile,
    *,
    target: str | None = None,
    allow_runtime_paths: bool = False,
    core_repo: Path | None = None,
    core_repo_lock_path: Path | None = None,
) -> dict[str, Any]:
    kit_root = Path(kit_root)
    metadata = verify_kit_metadata(kit_root, profile, target=target)
    manifest = None
    manifest_path = kit_root / KIT_MANIFEST_NAME
    if manifest_path.exists() or manifest_path.is_symlink():
        manifest = _verify_tree_manifest(
            kit_root,
            profile,
            allow_runtime_paths=allow_runtime_paths,
        )
    elif profile.require_manifest:
        raise LiveKitError("live kit manifest.json is missing")
    else:
        verify_core_export(kit_root / CORE_DIR_NAME, profile)
    if core_repo is not None:
        if core_repo_lock_path is not None and profile.require_manifest:
            kit_lock = _read_regular(
                kit_root / CORE_LOCK_NAME, "kit core.lock"
            )
            repo_lock = _read_regular(
                Path(core_repo_lock_path), "repository core.lock"
            )
            if kit_lock != repo_lock:
                raise LiveKitError(
                    "kit core.lock differs from repository core.lock"
                )
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-live-kit-git-"
        ) as temporary:
            expected_core = Path(temporary) / "core"
            try:
                export_core(
                    Path(core_repo),
                    expected_core,
                    tag=profile.core_tag,
                    commit=profile.core_commit,
                )
            except CoreExportError as error:
                raise LiveKitError(
                    f"cannot export expected Core from Git: {error}"
                ) from error
            expected_files, _ = _scan_tree(expected_core, "Git Core export")
            kit_files, _ = _scan_tree(kit_root / CORE_DIR_NAME, "kit Core")
            kit_files.pop(CORE_MANIFEST_NAME, None)
            if set(expected_files) != set(kit_files):
                raise LiveKitError(
                    "kit Core file set differs from Git objects"
                )
            for name, expected_path in expected_files.items():
                expected_data = _read_regular(
                    expected_path, f"Git Core file {name}"
                )
                actual_data = _read_regular(
                    kit_files[name], f"kit Core file {name}"
                )
                if expected_data != actual_data:
                    raise LiveKitError(
                        f"kit Core file differs from Git object: {name}"
                    )
    return {
        "profile": profile.name,
        "kit": metadata,
        "manifest": manifest,
        "core": verify_core_export(
            kit_root / CORE_DIR_NAME,
            profile,
            lock_path=(
                kit_root / CORE_LOCK_NAME if profile.require_manifest else None
            ),
        ),
    }


def verify_archive(
    archive_path: Path,
    profile: KitProfile,
    *,
    expected_sha256: str | None = None,
    target: str | None = None,
    core_repo: Path | None = None,
    core_repo_lock_path: Path | None = None,
) -> dict[str, Any]:
    archive_path = Path(archive_path)
    raw = _read_regular(archive_path, "live kit archive")
    digest = sha256_bytes(raw)
    if expected_sha256 is not None:
        if digest != _validate_sha256(expected_sha256, "archive checksum"):
            raise LiveKitError(f"SHA-256 mismatch for {archive_path.name}")
    with tempfile.TemporaryDirectory(prefix="coinpaper-live-kit-") as temporary:
        extracted = Path(temporary) / "extracted"
        extracted.mkdir()
        with zipfile.ZipFile(archive_path) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if names != sorted(names):
                raise LiveKitError("live kit archive entries are not sorted")
            if len(set(names)) != len(names):
                raise LiveKitError("live kit archive has duplicate entries")
            roots: set[str] = set()
            for info in infos:
                name = info.filename
                if (
                    name.startswith("/")
                    or not name
                    or "\\" in name
                    or any(part in ("", ".", "..") for part in name.split("/"))
                ):
                    raise LiveKitError(f"unsafe archive path: {name!r}")
                roots.add(name.split("/", 1)[0])
                mode_bits = info.external_attr >> 16
                file_type = stat.S_IFMT(mode_bits)
                if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
                    raise LiveKitError(
                        f"special entry not allowed in archive: {name}"
                    )
                if info.is_dir():
                    continue
                relative = name.split("/", 1)[1] if "/" in name else name
                _validate_rel_path(relative)
                destination = extracted / relative
                parent = destination.parent
                parent.mkdir(parents=True, exist_ok=True)
                if destination.exists():
                    raise LiveKitError(
                        f"duplicate archive path: {name}"
                    )
                destination.write_bytes(archive.read(info))
                os.chmod(
                    destination,
                    0o755
                    if mode_bits & 0o111
                    else 0o644,
                )
            if len(roots) != 1:
                raise LiveKitError(
                    "live kit archive must have exactly one root directory"
                )
            root_name = next(iter(roots))
        details = verify_live_kit_tree(
            extracted,
            profile,
            target=target,
            core_repo=core_repo,
            core_repo_lock_path=core_repo_lock_path,
        )
        if root_name != details["kit"]["name"]:
            raise LiveKitError(
                f"archive root {root_name!r} differs from kit name "
                f"{details['kit']['name']!r}"
            )
        details["archive"] = archive_path.name
        details["sha256"] = digest
        details["size"] = len(raw)
        return details


def parse_checksum_text(text: str, label: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split("  ", 1)
        if len(parts) != 2:
            raise LiveKitError(
                f"invalid checksum line {line_number} in {label}"
            )
        digest = _validate_sha256(
            parts[0], f"{label} line {line_number}"
        )
        name = parts[1].strip()
        _validate_rel_path(name)
        if "/" in name:
            raise LiveKitError(
                f"checksum filename must not contain a directory: {name}"
            )
        if name in entries:
            raise LiveKitError(f"duplicate checksum entry: {name}")
        entries[name] = digest
    if not entries:
        raise LiveKitError(f"checksum file is empty: {label}")
    return entries


def verify_checksum_file(
    checksum_path: Path,
    directory: Path,
    expected_names: set[str],
) -> dict[str, str]:
    checksum_path = Path(checksum_path)
    directory = Path(directory)
    entries = parse_checksum_text(
        _read_regular(checksum_path, "checksum file").decode("utf-8"),
        str(checksum_path),
    )
    if set(entries) != expected_names:
        raise LiveKitError(
            "checksum file entries differ from expected archives: "
            f"{sorted(entries)} != {sorted(expected_names)}"
        )
    for name, expected in entries.items():
        archive_path = directory / name
        raw = _read_regular(archive_path, f"archive {name}")
        if sha256_bytes(raw) != expected:
            raise LiveKitError(f"SHA-256 mismatch for {name}")
    return entries
