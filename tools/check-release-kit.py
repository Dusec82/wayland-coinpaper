#!/usr/bin/env python3
"""Verify the built release kit deterministically and check its contents."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from coinpaper_wayland.delivery import (
    DESKTOP_NAME,
    ICON_KIT_PATH,
    KIT_NAME,
    KIT_VERSION,
    verify_kit,
)

DEFAULT_CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
DEFAULT_ARCHIVE = (
    PROJECT_ROOT
    / "dist"
    / f"{KIT_NAME}-install-{KIT_VERSION}.zip"
)
REQUIRED_RELEASE_FILES = (
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "README.md",
    "README.ru.md",
    "CHANGELOG.md",
    "CHANGELOG.ru.md",
    "RELEASE_NOTES.md",
    "RELEASE_NOTES.ru.md",
    "QUICKSTART.md",
    "QUICKSTART.ru.md",
    "COMPATIBILITY.md",
    "COMPATIBILITY.ru.md",
    "install.py",
    "install.sh",
    "uninstall.sh",
    "launch.py",
)
REQUIRED_CORE_LICENSE_DOCUMENTS = (
    "LICENSE",
    "ORIGIN.md",
    "data/NOTICE.md",
    "data/SunCalc-LICENSE.txt",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _extract_archive(archive: Path, target: Path) -> Path:
    target.mkdir(parents=True)
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        for name in names:
            member = Path(name)
            if member.is_absolute() or ".." in member.parts:
                raise RuntimeError(f"unsafe archive path: {name}")
        bundle.extractall(target)
        for info in bundle.infolist():
            if info.is_dir():
                continue
            mode = (info.external_attr >> 16) & 0o777
            os.chmod(target / info.filename, mode or 0o644)
        roots = [path for path in target.iterdir() if path.is_dir()]
        expected_root = f"{KIT_NAME}-{KIT_VERSION}"
        if len(roots) != 1 or roots[0].name != expected_root:
            raise RuntimeError(
                "archive must contain exactly one root directory "
                f"{expected_root}"
            )
        return roots[0]


def check_release_kit(archive: Path, core_repo: Path) -> str:
    archive = Path(archive).resolve()
    core_repo = Path(core_repo).resolve()
    checksum = Path(f"{archive}.sha256")
    if not archive.is_file():
        raise RuntimeError(f"release archive not found: {archive}")
    if not checksum.is_file():
        raise RuntimeError(f"checksum file not found: {checksum}")
    digest = _sha256(archive)
    expected_checksum = f"{digest}  {archive.name}\n"
    actual_checksum = checksum.read_text(encoding="utf-8")
    if actual_checksum != expected_checksum:
        raise RuntimeError(
            f"SHA-256 mismatch for {archive.name}: "
            f"checksum file has {actual_checksum.strip()!r}, "
            f"computed {digest}"
        )

    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        if names != sorted(names):
            raise RuntimeError("archive entries are not sorted")
        expected_prefix = f"{KIT_NAME}-{KIT_VERSION}/"
        if not all(name.startswith(expected_prefix) for name in names):
            raise RuntimeError("archive contains an unexpected root path")
        if any(
            "__pycache__" in name
            or name.endswith(".pyc")
            or "/tests/" in f"/{name}"
            or name.startswith(f"{expected_prefix}tools/")
            or name.startswith(f"{expected_prefix}fixtures/")
            for name in names
        ):
            raise RuntimeError("archive contains development-only files")

    with tempfile.TemporaryDirectory(prefix="coinpaper-release-check-") as tmp:
        temporary = Path(tmp)
        kit_root = _extract_archive(archive, temporary / "kit")
        manifest = verify_kit(kit_root)
        if manifest["kit"] != KIT_NAME:
            raise RuntimeError("manifest kit name mismatch")
        if manifest["kit_version"] != KIT_VERSION:
            raise RuntimeError(
                "manifest kit_version mismatch: "
                f"{manifest['kit_version']!r} != {KIT_VERSION!r}"
            )
        for relative, source in (
            (DESKTOP_NAME, PROJECT_ROOT / "packaging" / DESKTOP_NAME),
            (
                ICON_KIT_PATH,
                PROJECT_ROOT / "packaging" / ICON_KIT_PATH,
            ),
        ):
            path = kit_root / relative
            if not path.is_file():
                raise RuntimeError(
                    f"release kit is missing {relative}"
                )
            if path.read_bytes() != source.read_bytes():
                raise RuntimeError(
                    f"release kit {relative} differs from repository "
                    "packaging asset"
                )
        for relative in REQUIRED_RELEASE_FILES:
            path = kit_root / relative
            if not path.is_file():
                raise RuntimeError(
                    f"release kit is missing {relative}"
                )
            if path.read_bytes() != (PROJECT_ROOT / relative).read_bytes():
                raise RuntimeError(
                    f"release kit {relative} differs from repository"
                )
        for relative in REQUIRED_CORE_LICENSE_DOCUMENTS:
            if not (kit_root / "core" / relative).is_file():
                raise RuntimeError(
                    f"release kit is missing Core license/attribution "
                    f"file core/{relative}"
                )
        lock = json.loads(
            (kit_root / "core.lock").read_text(encoding="utf-8")
        )
        core_hashes = {
            entry["path"]: entry["sha256"]
            for entry in lock["files"]
        }
        for relative in lock["licenses"]:
            actual = hashlib.sha256(
                (kit_root / "core" / relative).read_bytes()
            ).hexdigest()
            if actual != core_hashes[relative]:
                raise RuntimeError(
                    f"Core license/attribution hash mismatch: "
                    f"core/{relative}"
                )
        second_output = temporary / "second-dist"
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(PROJECT_ROOT / "tools" / "build-install-kit.py"),
                "--core-repo",
                str(core_repo),
                "--output-dir",
                str(second_output),
            ],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=180,
        )
        if result.returncode != 0:
            raise RuntimeError(
                "second kit build failed: "
                + (result.stderr or result.stdout).strip()
            )
        rebuilt = second_output / archive.name
        rebuilt_checksum = Path(f"{rebuilt}.sha256")
        if not rebuilt.is_file() or not rebuilt_checksum.is_file():
            raise RuntimeError("second kit build produced unexpected files")
        if rebuilt.read_bytes() != archive.read_bytes():
            raise RuntimeError(
                "reproducibility failure: repeated ZIP build differs"
            )
        if rebuilt_checksum.read_bytes() != checksum.read_bytes():
            raise RuntimeError(
                "reproducibility failure: repeated checksum differs"
            )

    return (
        f"Release kit verified: {archive.name}, SHA-256 {digest}, "
        f"{len(names)} entries, {len(manifest['files'])} manifest files"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive",
        type=Path,
        default=DEFAULT_ARCHIVE,
        help=f"release ZIP (default: {DEFAULT_ARCHIVE})",
    )
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=DEFAULT_CORE_REPO,
        help="path to the Core Git repository (default: ../coinpaper-core)",
    )
    args = parser.parse_args(argv)
    try:
        print(check_release_kit(args.archive, args.core_repo))
    except Exception as error:
        print(f"check-release-kit: error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
