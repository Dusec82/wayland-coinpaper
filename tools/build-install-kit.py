#!/usr/bin/env python3
"""Build a reproducible standalone Coinpaper Wayland installation kit."""

from __future__ import annotations

import argparse
import os
import stat
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import BinaryIO, Callable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
for _path in (PROJECT_ROOT, TOOLS_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from coinpaper_wayland.core import (
    CORE_COMMIT,
    CORE_TAG,
    export_core,
    load_core_lock,
    verify_exported_runtime,
)
from coinpaper_wayland.delivery import (
    DESKTOP_NAME,
    ICON_KIT_PATH,
    KIT_NAME,
    KIT_VERSION,
    MANIFEST_NAME,
    build_manifest,
    sha256_file,
    verify_kit,
    write_manifest,
)
from kit_common import (
    HELPER_SOURCE_PATH,
    SUPPORTED_ARCHITECTURES,
    archive_name,
    checksum_name,
    helper_relative_path,
    host_arch,
    kit_root_name,
    normalize_arch,
    read_helper_file,
)

ZIP_TIMESTAMP = (2026, 12, 21, 0, 0, 0)
DEFAULT_CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "dist"
KIT_ROOT_NAME = kit_root_name("x86_64")
ARCHIVE_NAME = archive_name("x86_64")
TOP_LEVEL_FILES = (
    ("install.py", 0o755),
    ("install.sh", 0o755),
    ("uninstall.sh", 0o755),
    ("launch.py", 0o644),
    ("LICENSE", 0o644),
    ("THIRD_PARTY_NOTICES.md", 0o644),
    ("README.md", 0o644),
    ("README.ru.md", 0o644),
    ("CHANGELOG.md", 0o644),
    ("CHANGELOG.ru.md", 0o644),
    ("RELEASE_NOTES.md", 0o644),
    ("RELEASE_NOTES.ru.md", 0o644),
    ("QUICKSTART.md", 0o644),
    ("QUICKSTART.ru.md", 0o644),
    ("COMPATIBILITY.md", 0o644),
    ("COMPATIBILITY.ru.md", 0o644),
)


def _copy_file(source: Path, target: Path, mode: int) -> None:
    info = os.lstat(source)
    if stat.S_ISLNK(info.st_mode):
        raise RuntimeError(f"symbolic link not allowed in source: {source}")
    if not stat.S_ISREG(info.st_mode):
        raise RuntimeError(f"source is not a regular file: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(source.read_bytes())
    os.chmod(target, mode)


def _copy_package(staging: Path) -> None:
    source_root = PROJECT_ROOT / "coinpaper_wayland"
    for source in sorted(source_root.rglob("*")):
        relative = source.relative_to(source_root)
        if "__pycache__" in relative.parts or source.suffix == ".pyc":
            continue
        info = os.lstat(source)
        if stat.S_ISDIR(info.st_mode):
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise RuntimeError(
                f"unexpected package entry: {source}"
            )
        _copy_file(
            source,
            staging / "coinpaper_wayland" / relative,
            0o755 if stat.S_IMODE(info.st_mode) & 0o111 else 0o644,
        )


def _resolve_helper(arch: str, helper: Path | None) -> bytes:
    if helper is None:
        native = host_arch()
        if arch != native:
            raise RuntimeError(
                f"cross-architecture build for {arch} requires --helper "
                f"(native host architecture is {native})"
            )
        from coinpaper_wayland.adapters.layer_shell import build_helper

        helper_path = build_helper()
        return read_helper_file(
            helper_path,
            expected_arch=arch,
            label="native Layer Shell helper",
        )
    return read_helper_file(
        Path(helper),
        expected_arch=arch,
        label="provided Layer Shell helper",
    )


def _copy_helper(
    staging: Path,
    helper_bytes: bytes,
) -> None:
    source = PROJECT_ROOT / HELPER_SOURCE_PATH
    info = os.lstat(source)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise RuntimeError(
            f"Layer Shell helper source is not a regular file: {source}"
        )
    relative = helper_relative_path(source.read_bytes())
    target = staging / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(helper_bytes)
    os.chmod(target, 0o644)


def _copy_desktop_integration(staging: Path) -> None:
    _copy_file(
        PROJECT_ROOT / "packaging" / DESKTOP_NAME,
        staging / DESKTOP_NAME,
        0o644,
    )
    _copy_file(
        PROJECT_ROOT / "packaging" / ICON_KIT_PATH,
        staging / ICON_KIT_PATH,
        0o644,
    )


def _atomic_write(
    output_dir: Path,
    filename: str,
    writer: Callable[[BinaryIO], None],
) -> Path:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{filename}.",
        suffix=".tmp",
        dir=str(output_dir),
    )
    temporary: Path | None = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            writer(stream)
            os.fchmod(stream.fileno(), 0o644)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output_dir / filename)
        temporary = None
    except BaseException:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        raise
    return output_dir / filename


def _prepare_temp_file(
    output_dir: Path,
    filename: str,
    writer: Callable[[BinaryIO], None],
) -> Path:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{filename}.",
        suffix=".tmp",
        dir=str(output_dir),
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            writer(stream)
            os.fchmod(stream.fileno(), 0o644)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        raise
    return temporary


def _write_output_pair(
    output_dir: Path,
    archive_filename: str,
    checksum_filename: str,
    write_archive: Callable[[BinaryIO], None],
) -> tuple[Path, Path]:
    """Replace ZIP and checksum as a pair, restoring old files on failure."""
    output_dir = Path(output_dir)
    archive_path = output_dir / archive_filename
    checksum_path = output_dir / checksum_filename
    output_dir.mkdir(parents=True, exist_ok=True)
    for path in (archive_path, checksum_path):
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            continue
        except OSError:
            raise
        if not (
            stat.S_ISREG(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
        ):
            raise RuntimeError(
                f"refusing to replace non-regular output: {path}"
            )
    temp_archive: Path | None = None
    temp_checksum: Path | None = None
    backup_dir: Path | None = None
    backups: dict[Path, Path] = {}
    placed: set[Path] = set()
    try:
        temp_archive = _prepare_temp_file(
            output_dir, archive_filename, write_archive
        )
        digest = sha256_file(temp_archive)
        checksum_content = (
            f"{digest}  {archive_filename}\n".encode("utf-8")
        )

        def write_checksum(stream: BinaryIO) -> None:
            stream.write(checksum_content)

        temp_checksum = _prepare_temp_file(
            output_dir, checksum_filename, write_checksum
        )
        existing = [
            path
            for path in (archive_path, checksum_path)
            if os.path.lexists(path)
        ]
        if existing:
            backup_dir = Path(
                tempfile.mkdtemp(
                    prefix=".release-backup-",
                    dir=str(output_dir),
                )
            )
            for index, path in enumerate(existing):
                backup = backup_dir / f"{index}-{path.name}"
                os.rename(path, backup)
                backups[path] = backup
        os.replace(temp_archive, archive_path)
        placed.add(archive_path)
        temp_archive = None
        os.replace(temp_checksum, checksum_path)
        placed.add(checksum_path)
        temp_checksum = None
    except BaseException:
        rollback_errors: list[str] = []
        for path in (archive_path, checksum_path):
            backup = backups.get(path)
            if backup is not None:
                try:
                    os.rename(backup, path)
                except OSError as error:
                    rollback_errors.append(f"{path}: {error}")
            elif path in placed:
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
                except OSError as error:
                    rollback_errors.append(f"{path}: {error}")
        for temporary in (temp_archive, temp_checksum):
            if temporary is not None:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    pass
        if backup_dir is not None and not rollback_errors:
            try:
                backup_dir.rmdir()
            except OSError:
                pass
        if rollback_errors:
            raise RuntimeError(
                "failed to restore previous release outputs: "
                + "; ".join(rollback_errors)
            )
        raise
    else:
        if backup_dir is not None:
            for backup in backups.values():
                try:
                    backup.unlink()
                except FileNotFoundError:
                    pass
            try:
                backup_dir.rmdir()
            except OSError:
                pass
    return archive_path, checksum_path


def build_kit(
    core_repo: Path,
    output_dir: Path,
    *,
    arch: str | None = None,
    helper: Path | None = None,
) -> tuple[Path, Path]:
    expected_arch = normalize_arch(arch)
    helper_bytes = _resolve_helper(expected_arch, helper)
    root_name = kit_root_name(expected_arch)
    archive_filename = archive_name(expected_arch)
    checksum_filename = checksum_name(expected_arch)
    lock = load_core_lock(PROJECT_ROOT / "core.lock")
    if (lock.tag, lock.commit) != (CORE_TAG, CORE_COMMIT):
        raise RuntimeError(
            "core.lock does not match CORE_TAG/CORE_COMMIT"
        )
    with tempfile.TemporaryDirectory(prefix="coinpaper-install-kit-") as tmp:
        staging = Path(tmp) / root_name
        staging.mkdir()
        export_core(core_repo, staging / "core")
        verify_exported_runtime(
            staging / "core",
            lock_path=PROJECT_ROOT / "core.lock",
        )
        _copy_file(
            PROJECT_ROOT / "core.lock",
            staging / "core.lock",
            0o644,
        )
        _copy_package(staging)
        for name, mode in TOP_LEVEL_FILES:
            _copy_file(
                PROJECT_ROOT / name,
                staging / name,
                mode,
            )
        _copy_desktop_integration(staging)
        _copy_helper(staging, helper_bytes)
        manifest = build_manifest(
            staging,
            schema=2,
            arch=expected_arch,
        )
        write_manifest(staging, manifest)
        verify_kit(staging)
        entries = sorted(
            (path for path in staging.rglob("*") if path.is_file()),
            key=lambda path: path.relative_to(staging).as_posix(),
        )

        def write_archive(stream: BinaryIO) -> None:
            with zipfile.ZipFile(
                stream,
                "w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            ) as archive:
                for path in entries:
                    relative = path.relative_to(staging).as_posix()
                    arcname = f"{root_name}/{relative}"
                    info = zipfile.ZipInfo(
                        arcname, date_time=ZIP_TIMESTAMP
                    )
                    info.create_system = 3
                    mode = (
                        0o100755
                        if stat.S_IMODE(os.lstat(path).st_mode) & 0o111
                        else 0o100644
                    )
                    info.external_attr = mode << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    archive.writestr(info, path.read_bytes())

        archive_path, checksum_path = _write_output_pair(
            Path(output_dir),
            archive_filename,
            checksum_filename,
            write_archive,
        )
    return archive_path, checksum_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=DEFAULT_CORE_REPO,
        help="path to the Core Git repository (default: ../coinpaper-core)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="directory for the archive and checksum",
    )
    parser.add_argument(
        "--arch",
        choices=SUPPORTED_ARCHITECTURES,
        default=None,
        help="target kit architecture (default: host architecture)",
    )
    parser.add_argument(
        "--helper",
        type=Path,
        default=None,
        help="prebuilt Layer Shell helper ELF for --arch",
    )
    args = parser.parse_args(argv)
    try:
        archive, checksum = build_kit(
            args.core_repo,
            args.output_dir,
            arch=args.arch,
            helper=args.helper,
        )
    except (
        OSError,
        RuntimeError,
        ValueError,
    ) as error:
        print(
            f"build-install-kit: error: {error}",
            file=sys.stderr,
        )
        return 1
    print(archive)
    print(f"sha256 {sha256_file(archive)}")
    print(checksum)
    return 0


if __name__ == "__main__":
    sys.exit(main())
