#!/usr/bin/env python3
"""Build reproducible standalone W6.5 live verification kits."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from coinpaper_wayland.core import (
    CORE_COMMIT,
    CORE_TAG,
    export_core,
    load_core_lock,
)
from coinpaper_wayland.live_kit import (
    CORE_DIR_NAME,
    CORE_LOCK_NAME,
    KIT_METADATA_NAME,
    W65_KIT_PROFILE,
    W65_KIT_VERSION,
    LiveKitError,
    build_tree_manifest,
    sha256_file,
    verify_archive,
    verify_checksum_file,
    verify_core_export,
    verify_live_kit_tree,
    write_core_manifest,
    write_tree_manifest,
)

DEFAULT_CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "dist"
TARGETS = ("hyprland", "niri")
KIT_VERSION = W65_KIT_VERSION
ZIP_TIMESTAMP = (2026, 12, 27, 0, 0, 0)
BUILT_AT = "2026-12-27T00:00:00+0300"
CHECKSUM_NAME = "coinpaper-wayland-w6.5-kits.sha256"


def archive_name(target: str) -> str:
    return f"coinpaper-wayland-w6.5-{target}-kit.zip"


def kit_name(target: str) -> str:
    return f"coinpaper-wayland-w6.5-{target}-kit"


def _copy_regular(source: Path, destination: Path, mode: int) -> None:
    info = os.lstat(source)
    if stat.S_ISLNK(info.st_mode):
        raise LiveKitError(f"symbolic link not allowed: {source}")
    if not stat.S_ISREG(info.st_mode):
        raise LiveKitError(f"not a regular file: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(source.read_bytes())
    os.chmod(destination, mode)


def _copy_package(staging: Path) -> None:
    source_root = PROJECT_ROOT / "coinpaper_wayland"
    for source in sorted(source_root.rglob("*")):
        relative = source.relative_to(source_root)
        if "__pycache__" in relative.parts or source.suffix == ".pyc":
            continue
        info = os.lstat(source)
        if stat.S_ISDIR(info.st_mode):
            continue
        _copy_regular(
            source,
            staging / "coinpaper_wayland" / relative,
            0o755 if stat.S_IMODE(info.st_mode) & 0o111 else 0o644,
        )


def _atomic_write(path: Path, data: bytes) -> Path:
    path = Path(path)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), 0o644)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        if temporary.exists():
            temporary.unlink()
        raise
    return path


def build_kit(
    target: str,
    core_dir: Path,
    output_dir: Path,
    lock,
) -> Path:
    name = kit_name(target)
    kit_source = PROJECT_ROOT / "kits" / "w6.5" / target
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"{name}-") as temporary:
        staging = Path(temporary) / name
        staging.mkdir(parents=True)
        _copy_package(staging)
        shutil.copytree(core_dir, staging / CORE_DIR_NAME)
        _copy_regular(
            PROJECT_ROOT / "core.lock",
            staging / CORE_LOCK_NAME,
            0o644,
        )
        _copy_regular(
            PROJECT_ROOT / "fixtures" / "btc_24h.json",
            staging / "fixtures" / "btc_24h.json",
            0o644,
        )
        for filename in ("run-live-check.sh", "README.md", "README.ru.md"):
            _copy_regular(
                kit_source / filename,
                staging / filename,
                0o755 if filename.endswith(".sh") else 0o644,
            )
        metadata = {
            "name": name,
            "target": target,
            "kit_version": KIT_VERSION,
            "built_at": BUILT_AT,
            "core": {
                "tag": lock.tag,
                "commit": lock.commit,
                "files": len(lock.files),
            },
            "engine_sha256": sha256_file(
                staging / "coinpaper_wayland" / "engine.py"
            ),
            "fixture_sha256": sha256_file(
                staging / "fixtures" / "btc_24h.json"
            ),
        }
        (staging / KIT_METADATA_NAME).write_text(
            json.dumps(
                metadata,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        os.chmod(staging / KIT_METADATA_NAME, 0o644)
        manifest = build_tree_manifest(
            staging,
            kit_name=name,
            profile=W65_KIT_PROFILE,
            lock=lock,
        )
        write_tree_manifest(staging, manifest)
        verify_live_kit_tree(
            staging,
            W65_KIT_PROFILE,
            target=target,
        )
        entries = sorted(
            (
                path.relative_to(staging).as_posix(),
                path,
            )
            for path in staging.rglob("*")
            if path.is_file()
        )
        archive_path = output_dir / archive_name(target)
        with tempfile.NamedTemporaryFile(
            prefix=f".{archive_path.name}.",
            suffix=".tmp",
            dir=str(output_dir),
            delete=False,
        ) as stream:
            temporary_archive = Path(stream.name)
        try:
            with zipfile.ZipFile(
                temporary_archive,
                "w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            ) as archive:
                for relative, path in entries:
                    mode = (
                        0o100755
                        if stat.S_IMODE(os.lstat(path).st_mode) & 0o111
                        else 0o100644
                    )
                    info = zipfile.ZipInfo(
                        f"{name}/{relative}",
                        date_time=ZIP_TIMESTAMP,
                    )
                    info.create_system = 3
                    info.external_attr = mode << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    archive.writestr(info, path.read_bytes())
            os.chmod(temporary_archive, 0o644)
            os.replace(temporary_archive, archive_path)
        finally:
            if temporary_archive.exists():
                temporary_archive.unlink()
        return archive_path


def build_kits(
    core_repo: Path,
    output_dir: Path,
) -> tuple[list[Path], Path]:
    lock = load_core_lock(PROJECT_ROOT / "core.lock")
    if (lock.tag, lock.commit) != (CORE_TAG, CORE_COMMIT):
        raise LiveKitError(
            "core.lock does not match CORE_TAG/CORE_COMMIT"
        )
    output_dir = Path(output_dir)
    with tempfile.TemporaryDirectory(
        prefix="coinpaper-w6.5-core-"
    ) as temporary:
        core_dir = Path(temporary) / "core"
        export_core(
            Path(core_repo),
            core_dir,
            tag=lock.tag,
            commit=lock.commit,
        )
        write_core_manifest(
            core_dir,
            tag=lock.tag,
            commit=lock.commit,
            lock=lock,
        )
        verify_core_export(
            core_dir,
            W65_KIT_PROFILE,
            lock_path=PROJECT_ROOT / "core.lock",
        )
        archives = [
            build_kit(target, core_dir, output_dir, lock)
            for target in TARGETS
        ]
    checksum_lines = "".join(
        f"{sha256_file(archive)}  {archive.name}\n"
        for archive in archives
    )
    checksum_path = _atomic_write(
        output_dir / CHECKSUM_NAME,
        checksum_lines.encode("utf-8"),
    )
    expected = {archive.name for archive in archives}
    verify_checksum_file(checksum_path, output_dir, expected)
    for archive in archives:
        target = "hyprland" if "hyprland" in archive.name else "niri"
        verify_archive(
            archive,
            W65_KIT_PROFILE,
            expected_sha256=sha256_file(archive),
            target=target,
            core_repo=Path(core_repo),
            core_repo_lock_path=PROJECT_ROOT / "core.lock",
        )
    return archives, checksum_path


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
        help="directory for new W6.5 archives and checksum",
    )
    args = parser.parse_args(argv)
    try:
        archives, checksum = build_kits(args.core_repo, args.output_dir)
    except (
        OSError,
        ValueError,
        RuntimeError,
        LiveKitError,
    ) as error:
        print(f"build-w6.5-kits: error: {error}", file=sys.stderr)
        return 1
    for archive in archives:
        print(f"{archive} ({archive.stat().st_size} bytes)")
        print(f"  sha256 {sha256_file(archive)}")
    print(f"checksums: {checksum}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
