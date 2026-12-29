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
sys.path.insert(0, str(PROJECT_ROOT))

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

ZIP_TIMESTAMP = (2026, 12, 21, 0, 0, 0)
DEFAULT_CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "dist"
KIT_ROOT_NAME = f"{KIT_NAME}-{KIT_VERSION}"
ARCHIVE_NAME = f"{KIT_NAME}-install-{KIT_VERSION}.zip"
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


def _copy_helper(staging: Path) -> None:
    from coinpaper_wayland.adapters.layer_shell import build_helper

    helper = build_helper()
    if helper.is_symlink() or not helper.is_file():
        raise RuntimeError(f"Layer Shell helper is not a regular file: {helper}")
    target = (
        staging
        / ".local"
        / "coinpaper-wayland"
        / helper.name
    )
    _copy_file(helper, target, 0o644)


def _copy_desktop_integration(staging: Path) -> None:
    _copy_file(
        PROJECT_ROOT / "packaging" / DESKTOP_NAME,
        staging / DESKTOP_NAME,
        0o644,
    )
    optional_icon = PROJECT_ROOT / "packaging" / ICON_KIT_PATH
    if optional_icon.exists() or optional_icon.is_symlink():
        _copy_file(optional_icon, staging / ICON_KIT_PATH, 0o644)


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


def build_kit(core_repo: Path, output_dir: Path) -> tuple[Path, Path]:
    lock = load_core_lock(PROJECT_ROOT / "core.lock")
    if (lock.tag, lock.commit) != (CORE_TAG, CORE_COMMIT):
        raise RuntimeError(
            "core.lock does not match CORE_TAG/CORE_COMMIT"
        )
    with tempfile.TemporaryDirectory(prefix="coinpaper-install-kit-") as tmp:
        staging = Path(tmp) / KIT_ROOT_NAME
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
        _copy_helper(staging)
        manifest = build_manifest(staging)
        write_manifest(staging, manifest)
        verify_kit(staging)
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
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
                    arcname = f"{KIT_ROOT_NAME}/{relative}"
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

        archive_path = _atomic_write(
            output_dir, ARCHIVE_NAME, write_archive
        )
    digest = sha256_file(archive_path)
    checksum_content = f"{digest}  {ARCHIVE_NAME}\n".encode("utf-8")

    def write_checksum(stream: BinaryIO) -> None:
        stream.write(checksum_content)

    checksum_path = _atomic_write(
        output_dir,
        f"{ARCHIVE_NAME}.sha256",
        write_checksum,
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
    args = parser.parse_args(argv)
    try:
        archive, checksum = build_kit(
            args.core_repo, args.output_dir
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
