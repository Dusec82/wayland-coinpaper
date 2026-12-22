"""Verify and export the pinned Coinpaper Core runtime from Git objects."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_LOCK_PATH = PROJECT_ROOT / "core.lock"

# Current Core pin for the renderer and W4 checks.
CORE_TAG = "v0.1.2"
CORE_COMMIT = "af48175f0d02fae0867d53dc2e4ab3c4b021fa3d"
# Accepted W3 kits and live runs remain reproducible on the qualified Core.
W3_CORE_TAG = "v0.1.0"
W3_CORE_COMMIT = "923214f2616c45e850d37b888d596a8f38abae88"

CORE_LOCK_SCHEMA = 1
BUNDLED_CORE_DIR_NAME = "core"
INSTALL_MARKER_NAME = "install.json"
LICENSE_AND_ATTRIBUTION_PATHS = (
    "LICENSE",
    "ORIGIN.md",
    "data/NOTICE.md",
    "data/SunCalc-LICENSE.txt",
)
_REGULAR_GIT_MODES = frozenset({"100644", "100755"})
_COMMIT_RE = re.compile(r"[0-9a-f]{40}\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_TAG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


class CoreExportError(RuntimeError):
    """Raised when Core cannot be verified or exported."""


@dataclass(frozen=True)
class LockedRuntimeFile:
    path: str
    mode: str
    size: int
    sha256: str


@dataclass(frozen=True)
class CoreLock:
    schema: int
    tag: str
    commit: str
    licenses: tuple[str, ...]
    files: tuple[LockedRuntimeFile, ...]


_QUOTE_MODULES: dict[str, object] = {}
_CITY_MODULES: dict[str, object] = {}


def _git(core_repo: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "--no-replace-objects", "-C", str(core_repo), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise CoreExportError(f"git {' '.join(args)} failed: {message}")
    return result.stdout


def _read_regular_file(path: Path, label: str) -> bytes:
    try:
        info = os.lstat(path)
    except OSError as error:
        raise CoreExportError(f"cannot read {label} {path}: {error}") from error
    if stat.S_ISLNK(info.st_mode):
        raise CoreExportError(f"{label} must not be a symbolic link: {path}")
    if not stat.S_ISREG(info.st_mode):
        raise CoreExportError(f"{label} must be a regular file: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as error:
        raise CoreExportError(f"cannot read {label} {path}: {error}") from error
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            raise CoreExportError(f"{label} must be a regular file: {path}")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            return stream.read()
    finally:
        os.close(fd)


def _validate_runtime_name(name: str) -> None:
    if not isinstance(name, str) or not name:
        raise CoreExportError(f"unsafe runtime path: {name!r}")
    if any(char in name for char in ("\0", "\n", "\r", "\\")):
        raise CoreExportError(f"unsafe runtime path: {name!r}")
    parts = name.split("/")
    if (
        name.startswith("/")
        or name.endswith("/")
        or any(part in ("", ".", "..") for part in parts)
        or PurePosixPath(name).as_posix() != name
    ):
        raise CoreExportError(f"unsafe runtime path: {name!r}")


def _require_exact_mapping(
    value: object,
    keys: set[str],
    label: str,
) -> dict[str, object]:
    if not isinstance(value, dict):
        raise CoreExportError(f"{label} must be a JSON object")
    actual = set(value)
    if actual != keys:
        missing = sorted(keys - actual)
        extra = sorted(actual - keys)
        raise CoreExportError(
            f"{label} has invalid keys (missing={missing}, extra={extra})"
        )
    return value


def load_core_lock(lock_path: Path = CORE_LOCK_PATH) -> CoreLock:
    """Read and validate the declared Core pin and runtime manifest."""
    lock_path = Path(lock_path)
    raw = _read_regular_file(lock_path, "Core lock file")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CoreExportError(f"invalid Core lock file {lock_path}: {error}") from error
    data = _require_exact_mapping(
        document,
        {"schema", "tag", "commit", "licenses", "files"},
        "core.lock",
    )
    schema = data["schema"]
    if type(schema) is not int or schema != CORE_LOCK_SCHEMA:
        raise CoreExportError(
            f"core.lock schema must be {CORE_LOCK_SCHEMA}, got {schema!r}"
        )
    tag = data["tag"]
    if not isinstance(tag, str) or not _TAG_RE.fullmatch(tag):
        raise CoreExportError(f"invalid core.lock tag: {tag!r}")
    commit = data["commit"]
    if not isinstance(commit, str) or not _COMMIT_RE.fullmatch(commit):
        raise CoreExportError(
            f"core.lock commit must be a full lowercase commit SHA, got {commit!r}"
        )

    licenses_value = data["licenses"]
    if not isinstance(licenses_value, list) or not licenses_value:
        raise CoreExportError("core.lock licenses must be a non-empty list")
    licenses: list[str] = []
    for value in licenses_value:
        if not isinstance(value, str):
            raise CoreExportError(f"invalid core.lock license path: {value!r}")
        _validate_runtime_name(value)
        if value in licenses:
            raise CoreExportError(f"duplicate core.lock license path: {value}")
        licenses.append(value)
    missing_licenses = [
        name
        for name in LICENSE_AND_ATTRIBUTION_PATHS
        if name not in licenses
    ]
    if missing_licenses:
        raise CoreExportError(
            "core.lock is missing license/attribution files: "
            + ", ".join(missing_licenses)
        )

    files_value = data["files"]
    if not isinstance(files_value, list) or not files_value:
        raise CoreExportError("core.lock files must be a non-empty list")
    files: list[LockedRuntimeFile] = []
    seen: set[str] = set()
    for index, value in enumerate(files_value):
        label = f"core.lock files[{index}]"
        item = _require_exact_mapping(
            value,
            {"path", "mode", "size", "sha256"},
            label,
        )
        name = item["path"]
        if not isinstance(name, str):
            raise CoreExportError(f"invalid {label} path: {name!r}")
        _validate_runtime_name(name)
        if name in seen:
            raise CoreExportError(f"duplicate core.lock file path: {name}")
        seen.add(name)
        mode = item["mode"]
        if not isinstance(mode, str) or mode not in _REGULAR_GIT_MODES:
            raise CoreExportError(
                f"{label} mode must be a regular Git file mode, got {mode!r}"
            )
        size = item["size"]
        if type(size) is not int or size < 0:
            raise CoreExportError(
                f"{label} size must be a non-negative integer, got {size!r}"
            )
        digest = item["sha256"]
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise CoreExportError(
                f"{label} sha256 must be a lowercase SHA-256 digest"
            )
        files.append(LockedRuntimeFile(name, mode, size, digest))
    missing_license_entries = [name for name in licenses if name not in seen]
    if missing_license_entries:
        raise CoreExportError(
            "core.lock licenses are absent from files: "
            + ", ".join(missing_license_entries)
        )
    return CoreLock(
        schema=schema,
        tag=tag,
        commit=commit,
        licenses=tuple(licenses),
        files=tuple(files),
    )


def _validate_core_repo(core_repo: Path) -> Path:
    core_repo = Path(core_repo)
    if core_repo.is_symlink():
        raise CoreExportError(
            f"Core repository path must not be a symbolic link: {core_repo}"
        )
    if not core_repo.is_dir():
        raise CoreExportError(f"Core repository not found: {core_repo}")
    return core_repo


def _verify_tag(core_repo: Path, tag: str, commit: str) -> None:
    tag_ref = f"refs/tags/{tag}"
    tag_type = _git(core_repo, "cat-file", "-t", tag_ref).decode().strip()
    if tag_type != "tag":
        raise CoreExportError(f"{tag} must be an annotated tag, got {tag_type!r}")
    resolved = _git(
        core_repo, "rev-parse", "--verify", f"{tag_ref}^{{commit}}"
    ).decode().strip()
    if resolved != commit:
        raise CoreExportError(
            f"{tag} resolves to {resolved}, expected {commit}"
        )


def _git_tree(core_repo: Path, commit: str) -> dict[str, tuple[str, str, str]]:
    raw = _git(core_repo, "ls-tree", "-r", "-z", "--full-tree", commit)
    entries: dict[str, tuple[str, str, str]] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        try:
            meta, raw_name = record.split(b"\t", 1)
            mode, kind, oid = meta.decode("ascii").split(" ", 2)
            name = raw_name.decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise CoreExportError(
                f"cannot parse Core tree for {commit}: {error}"
            ) from error
        if name in entries:
            raise CoreExportError(f"duplicate Core tree entry: {name}")
        entries[name] = (mode, kind, oid)
    return entries


def _runtime_names_from_tree(
    core_repo: Path,
    commit: str,
    tree: dict[str, tuple[str, str, str]],
) -> tuple[str, ...]:
    entry = tree.get("runtime.txt")
    if entry is None:
        raise CoreExportError(f"runtime.txt missing from Core {commit}")
    mode, kind, oid = entry
    if kind != "blob" or mode not in _REGULAR_GIT_MODES:
        raise CoreExportError(
            f"runtime.txt is not a regular file in Core {commit}: {mode} {kind}"
        )
    try:
        text = _git(core_repo, "cat-file", "blob", oid).decode("utf-8")
    except UnicodeDecodeError as error:
        raise CoreExportError("runtime.txt is not valid UTF-8") from error
    lines = text.splitlines()
    if not lines:
        raise CoreExportError("runtime.txt is empty")
    names: list[str] = []
    seen: set[str] = set()
    for line in lines:
        if not line or line != line.strip():
            raise CoreExportError(f"invalid runtime.txt entry: {line!r}")
        _validate_runtime_name(line)
        if line in seen:
            raise CoreExportError(f"duplicate runtime.txt entry: {line}")
        seen.add(line)
        names.append(line)
    return tuple(names)


def _read_tree_blob(
    core_repo: Path,
    commit: str,
    tree: dict[str, tuple[str, str, str]],
    name: str,
) -> tuple[str, bytes]:
    entry = tree.get(name)
    if entry is None:
        raise CoreExportError(f"runtime file missing from Core {commit}: {name}")
    mode, kind, oid = entry
    if kind != "blob" or mode not in _REGULAR_GIT_MODES:
        detail = "symbolic link" if mode == "120000" else f"{mode} {kind}"
        raise CoreExportError(
            f"Core runtime entry {name} is not a regular file ({detail})"
        )
    return mode, _git(core_repo, "cat-file", "blob", oid)


def _verify_locked_objects(
    core_repo: Path,
    lock: CoreLock,
) -> tuple[tuple[LockedRuntimeFile, ...], dict[str, bytes]]:
    _verify_tag(core_repo, lock.tag, lock.commit)
    tree = _git_tree(core_repo, lock.commit)
    runtime_names = _runtime_names_from_tree(core_repo, lock.commit, tree)
    lock_names = tuple(spec.path for spec in lock.files)
    if runtime_names != lock_names:
        missing = [name for name in lock_names if name not in runtime_names]
        extra = [name for name in runtime_names if name not in lock_names]
        message = f"runtime.txt of Core {lock.tag} differs from core.lock"
        if missing:
            message += f"; missing in runtime.txt: {', '.join(missing)}"
        if extra:
            message += f"; unexpected in runtime.txt: {', '.join(extra)}"
        if not missing and not extra:
            message += " (file order differs)"
        raise CoreExportError(message)
    contents: dict[str, bytes] = {}
    for spec in lock.files:
        mode, data = _read_tree_blob(
            core_repo, lock.commit, tree, spec.path
        )
        if mode != spec.mode:
            raise CoreExportError(
                f"Core runtime mode differs from core.lock for {spec.path}: "
                f"{mode} != {spec.mode}"
            )
        if len(data) != spec.size:
            raise CoreExportError(
                f"Core runtime size differs from core.lock for {spec.path}: "
                f"{len(data)} != {spec.size}"
            )
        digest = hashlib.sha256(data).hexdigest()
        if digest != spec.sha256:
            raise CoreExportError(
                f"Core runtime content differs from core.lock for {spec.path}"
            )
        contents[spec.path] = data
    return lock.files, contents


def _verify_legacy_objects(
    core_repo: Path,
    tag: str,
    commit: str,
) -> tuple[tuple[LockedRuntimeFile, ...], dict[str, bytes]]:
    _verify_tag(core_repo, tag, commit)
    tree = _git_tree(core_repo, commit)
    names = _runtime_names_from_tree(core_repo, commit, tree)
    missing = [
        name for name in LICENSE_AND_ATTRIBUTION_PATHS if name not in names
    ]
    if missing:
        raise CoreExportError(
            f"Core {tag} runtime is missing license/attribution files: "
            + ", ".join(missing)
        )
    specs: list[LockedRuntimeFile] = []
    contents: dict[str, bytes] = {}
    for name in names:
        mode, data = _read_tree_blob(core_repo, commit, tree, name)
        specs.append(
            LockedRuntimeFile(
                name,
                mode,
                len(data),
                hashlib.sha256(data).hexdigest(),
            )
        )
        contents[name] = data
    return tuple(specs), contents


def _walk_real_directory(path: Path, label: str, *, create: bool) -> Path:
    path = Path(path)
    if ".." in path.parts:
        raise CoreExportError(
            f"{label} must not contain '..': {path}"
        )
    absolute = Path(os.path.abspath(path))
    anchor = Path(absolute.anchor) if absolute.anchor else Path(".")
    parts = absolute.parts[1:] if absolute.anchor else absolute.parts
    current = anchor
    for part in parts:
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            if not create:
                raise CoreExportError(
                    f"{label} not found: {current}"
                ) from None
            try:
                os.mkdir(current, 0o755)
            except OSError as error:
                raise CoreExportError(
                    f"cannot create {label} directory {current}: {error}"
                ) from error
            info = os.lstat(current)
        except OSError as error:
            raise CoreExportError(
                f"cannot inspect {label} directory {current}: {error}"
            ) from error
        if stat.S_ISLNK(info.st_mode):
            raise CoreExportError(
                f"{label} must not traverse a symbolic link: {current}"
            )
        if not stat.S_ISDIR(info.st_mode):
            raise CoreExportError(f"{label} path is not a directory: {current}")
    return absolute


def _ensure_real_directory(path: Path, label: str) -> Path:
    return _walk_real_directory(path, label, create=True)


def _require_real_directory(path: Path, label: str) -> Path:
    return _walk_real_directory(path, label, create=False)


def _prepare_destination(destination: Path) -> Path:
    prepared = _ensure_real_directory(destination, "Core export destination")
    try:
        with os.scandir(prepared) as entries:
            if next(entries, None) is not None:
                raise CoreExportError(
                    f"Core export destination must be empty: {destination}"
                )
    except OSError as error:
        raise CoreExportError(
            f"cannot inspect Core export destination {destination}: {error}"
        ) from error
    return prepared


def _write_runtime(
    destination: Path,
    files: Sequence[LockedRuntimeFile],
    contents: dict[str, bytes],
) -> None:
    prepared = _prepare_destination(destination)
    for spec in files:
        parts = PurePosixPath(spec.path).parts
        parent = prepared
        for part in parts[:-1]:
            parent = parent / part
            try:
                info = os.lstat(parent)
            except FileNotFoundError:
                try:
                    os.mkdir(parent, 0o755)
                except OSError as error:
                    raise CoreExportError(
                        f"cannot create Core export directory {parent}: {error}"
                    ) from error
                info = os.lstat(parent)
            except OSError as error:
                raise CoreExportError(
                    f"cannot inspect Core export directory {parent}: {error}"
                ) from error
            if stat.S_ISLNK(info.st_mode):
                raise CoreExportError(
                    f"Core export path must not traverse a symbolic link: {parent}"
                )
            if not stat.S_ISDIR(info.st_mode):
                raise CoreExportError(
                    f"Core export path is not a directory: {parent}"
                )
        target = parent / parts[-1]
        mode = 0o755 if spec.mode == "100755" else 0o644
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(target, flags, mode)
        except OSError as error:
            raise CoreExportError(
                f"cannot create Core runtime file {spec.path}: {error}"
            ) from error
        try:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode):
                raise CoreExportError(
                    f"Core runtime target is not a regular file: {spec.path}"
                )
            os.fchmod(fd, mode)
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(contents[spec.path])
        finally:
            os.close(fd)


def _verify_runtime_directory(
    directory: Path,
    files: Sequence[LockedRuntimeFile],
) -> None:
    root = _require_real_directory(directory, "Core export directory")
    expected = {spec.path: spec for spec in files}
    expected_dirs: set[str] = set()
    for name in expected:
        parent = PurePosixPath(name).parent
        while parent != PurePosixPath("."):
            expected_dirs.add(parent.as_posix())
            parent = parent.parent
    seen_files: set[str] = set()

    def walk(absolute: Path, prefix: str) -> None:
        try:
            with os.scandir(absolute) as iterator:
                entries = sorted(
                    (entry.name, entry.path) for entry in iterator
                )
        except OSError as error:
            raise CoreExportError(
                f"cannot read Core export directory {absolute}: {error}"
            ) from error
        for name, path in entries:
            relative = f"{prefix}/{name}" if prefix else name
            try:
                info = os.lstat(path)
            except OSError as error:
                raise CoreExportError(
                    f"cannot inspect Core export entry {relative}: {error}"
                ) from error
            if stat.S_ISLNK(info.st_mode):
                raise CoreExportError(
                    f"symbolic link not allowed in Core export: {relative}"
                )
            if stat.S_ISDIR(info.st_mode):
                if relative not in expected_dirs:
                    raise CoreExportError(
                        f"unexpected directory in Core export: {relative}"
                    )
                walk(Path(path), relative)
            elif stat.S_ISREG(info.st_mode):
                spec = expected.get(relative)
                if spec is None:
                    raise CoreExportError(
                        f"unexpected file in Core export: {relative}"
                    )
                mode = 0o755 if spec.mode == "100755" else 0o644
                if stat.S_IMODE(info.st_mode) != mode:
                    raise CoreExportError(
                        f"Core runtime mode differs for {relative}"
                    )
                data = _read_regular_file(
                    Path(path), f"Core runtime file {relative}"
                )
                if (
                    len(data) != spec.size
                    or hashlib.sha256(data).hexdigest() != spec.sha256
                ):
                    raise CoreExportError(
                        f"Core runtime content differs for {relative}"
                    )
                seen_files.add(relative)
            else:
                raise CoreExportError(
                    f"special file not allowed in Core export: {relative}"
                )

    walk(root, "")
    missing = sorted(set(expected) - seen_files)
    if missing:
        raise CoreExportError(
            "missing files in Core export: " + ", ".join(missing)
        )


def verify_exported_runtime(
    core_dir: Path,
    lock: CoreLock | None = None,
    *,
    lock_path: Path = CORE_LOCK_PATH,
) -> CoreLock:
    """Verify an exported runtime directory against core.lock without links."""
    if lock is None:
        lock = load_core_lock(lock_path)
    _verify_runtime_directory(Path(core_dir), lock.files)
    return lock


def bundled_core_dir(project_root: Path | None = None) -> Path | None:
    """Return the verified bundled Core of an installed tree, if present."""
    root = Path(project_root) if project_root is not None else PROJECT_ROOT
    core_dir = root / BUNDLED_CORE_DIR_NAME
    marker = root / INSTALL_MARKER_NAME
    if not (
        core_dir.exists()
        or core_dir.is_symlink()
        or marker.exists()
        or marker.is_symlink()
    ):
        return None
    verify_exported_runtime(core_dir, lock_path=root / "core.lock")
    return core_dir


def verify_selected_bundled_core(
    core_dir: Path, project_root: Path | None = None
) -> Path:
    """Verify an explicitly selected bundled Core path in an installed tree."""
    requested = Path(core_dir)
    if ".." in requested.parts:
        raise CoreExportError(
            f"Core directory must not contain '..': {core_dir}"
        )
    root = Path(project_root) if project_root is not None else PROJECT_ROOT
    if ".." in root.parts:
        raise CoreExportError(
            f"Core project root must not contain '..': {root}"
        )
    marker = root / INSTALL_MARKER_NAME
    expected = root / BUNDLED_CORE_DIR_NAME
    if (
        marker.exists() or marker.is_symlink()
    ) and os.path.abspath(requested) == os.path.abspath(expected):
        verify_exported_runtime(expected, lock_path=root / "core.lock")
    return requested


def _export_runtime(
    destination: Path,
    files: Sequence[LockedRuntimeFile],
    contents: dict[str, bytes],
) -> Path:
    _write_runtime(destination, files, contents)
    _verify_runtime_directory(destination, files)
    return destination


def export_core(
    core_repo: Path,
    destination: Path,
    *,
    tag: str = CORE_TAG,
    commit: str = CORE_COMMIT,
    lock_path: Path = CORE_LOCK_PATH,
) -> Path:
    """Verify a pinned Core tag and export its runtime from Git objects.

    The current pin from core.lock is verified against the tag, runtime.txt
    and every Git blob. The explicitly qualified W3 pin stays exportable from
    its own annotated tag for reproducibility.
    """
    core_repo = _validate_core_repo(core_repo)
    destination = Path(destination)
    if (tag, commit) == (W3_CORE_TAG, W3_CORE_COMMIT):
        files, contents = _verify_legacy_objects(core_repo, tag, commit)
    else:
        lock = load_core_lock(lock_path)
        if (tag, commit) != (lock.tag, lock.commit):
            raise CoreExportError(
                f"Core {tag} {commit} is not pinned by {lock_path}"
            )
        files, contents = _verify_locked_objects(core_repo, lock)
    return _export_runtime(destination, files, contents)


def load_core_quotes(core_dir: Path):
    """Load Core scripts/quotes.py from an exported runtime directory."""
    path = Path(core_dir) / "scripts" / "quotes.py"
    if not path.is_file():
        raise FileNotFoundError(f"Core quote module missing: {path}")
    key = str(path.resolve())
    cached = _QUOTE_MODULES.get(key)
    if cached is not None:
        return cached
    name = f"_coinpaper_core_quotes_{len(_QUOTE_MODULES)}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load Core quote module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    _QUOTE_MODULES[key] = module
    return module


def load_core_cities(core_dir: Path):
    """Load Core scripts/cities.py from an exported runtime directory."""
    path = Path(core_dir) / "scripts" / "cities.py"
    if not path.is_file():
        raise FileNotFoundError(f"Core city module missing: {path}")
    key = str(path.resolve())
    cached = _CITY_MODULES.get(key)
    if cached is not None:
        return cached
    name = f"_coinpaper_core_cities_{len(_CITY_MODULES)}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load Core city module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    _CITY_MODULES[key] = module
    return module
