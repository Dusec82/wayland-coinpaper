#!/usr/bin/env python3
"""Verify the built release kit deterministically and check its contents."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
for _path in (PROJECT_ROOT, TOOLS_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from coinpaper_wayland.delivery import (
    DESKTOP_NAME,
    ICON_KIT_PATH,
    KIT_NAME,
    KIT_VERSION,
    MANIFEST_SCHEMA_V2,
    MANIFEST_SCHEMA_V3,
    universal_helper_path,
    verify_kit,
)
from kit_common import (
    HELPER_SOURCE_PATH,
    SUPPORTED_ARCHITECTURES,
    archive_name,
    helper_relative_path,
    host_arch,
    kit_root_name,
    normalize_arch,
    public_archive_name,
    public_checksum_name,
    public_kit_root_name,
    read_helper_file,
)

DEFAULT_CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
DEFAULT_ARCHIVE = (
    PROJECT_ROOT
    / "dist"
    / archive_name("x86_64")
)
DEFAULT_UNIVERSAL_ARCHIVE = (
    PROJECT_ROOT
    / "dist"
    / "universal"
    / public_archive_name()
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


def _default_archive(universal: bool) -> Path:
    return (
        DEFAULT_UNIVERSAL_ARCHIVE
        if universal
        else DEFAULT_ARCHIVE
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _validate_member_name(name: str, expected_root: str) -> tuple[str, ...] | None:
    if (
        not name
        or "\0" in name
        or "\\" in name
        or name.startswith("/")
    ):
        raise RuntimeError(f"unsafe archive path: {name!r}")
    parts = name.split("/")
    if not parts[0] or parts[0] in (".", ".."):
        raise RuntimeError(f"unsafe archive path: {name!r}")
    if parts[0] != expected_root:
        raise RuntimeError(f"archive contains an unexpected root path: {name}")
    if len(parts) == 1 or parts == [expected_root, ""]:
        return None
    relative_parts = parts[1:]
    if relative_parts and relative_parts[-1] == "":
        relative_parts = relative_parts[:-1]
    if not relative_parts or any(
        part in ("", ".", "..") for part in relative_parts
    ):
        raise RuntimeError(f"unsafe archive path: {name!r}")
    return tuple(relative_parts)


def _extract_archive(archive: Path, target: Path, expected_root: str) -> Path:
    target.mkdir(parents=True)
    target_resolved = target.resolve()
    kit_root = target_resolved / expected_root
    with zipfile.ZipFile(archive) as bundle:
        infos = bundle.infolist()
        entries: list[tuple[zipfile.ZipInfo, tuple[str, ...]]] = []
        for info in infos:
            relative = _validate_member_name(info.filename, expected_root)
            if stat.S_ISLNK((info.external_attr >> 16) & 0xFFFF):
                raise RuntimeError(
                    f"symbolic link not allowed in archive: {info.filename}"
                )
            if relative is None or info.is_dir():
                continue
            destination = kit_root.joinpath(*relative)
            try:
                destination.resolve(strict=False).relative_to(
                    target_resolved
                )
            except ValueError as error:
                raise RuntimeError(
                    f"archive path escapes extraction directory: "
                    f"{info.filename}"
                ) from error
            entries.append((info, relative))
        kit_root.mkdir(parents=True, exist_ok=True)
        for info, relative in entries:
            destination = kit_root.joinpath(*relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(bundle.read(info))
            mode = (info.external_attr >> 16) & 0o777
            os.chmod(destination, mode or 0o644)
    if not kit_root.is_dir() or kit_root.is_symlink():
        raise RuntimeError(
            "archive must contain exactly one root directory "
            f"{expected_root}"
        )
    return kit_root


def _release_arch_from_name(archive_name_value: str) -> str:
    for arch in SUPPORTED_ARCHITECTURES:
        if archive_name_value == archive_name(arch):
            return arch
    expected = ", ".join(archive_name(arch) for arch in SUPPORTED_ARCHITECTURES)
    raise RuntimeError(
        f"unexpected release archive name: {archive_name_value!r}; "
        f"expected one of: {expected}"
    )


def check_release_kit(
    archive: Path,
    core_repo: Path,
    *,
    arch: str | None = None,
    helper: Path | None = None,
    universal: bool = False,
    helper_x86_64: Path | None = None,
    helper_aarch64: Path | None = None,
) -> str:
    archive = Path(archive).resolve()
    core_repo = Path(core_repo).resolve()
    if universal:
        if arch is not None or helper is not None:
            raise RuntimeError(
                "--universal cannot be combined with --arch/--helper"
            )
        if helper_x86_64 is None or helper_aarch64 is None:
            raise RuntimeError(
                "--universal requires both --helper-x86_64 and "
                "--helper-aarch64"
            )
        expected_arch: str | None = None
        expected_archive_name = public_archive_name()
        expected_root = public_kit_root_name()
        expected_checksum_name = public_checksum_name()
    else:
        if helper_x86_64 is not None or helper_aarch64 is not None:
            raise RuntimeError(
                "--helper-x86_64 and --helper-aarch64 require --universal"
            )
        inferred_arch = _release_arch_from_name(archive.name)
        if arch is not None:
            expected_arch = normalize_arch(arch)
            if expected_arch != inferred_arch:
                raise RuntimeError(
                    f"archive name {archive.name!r} does not match --arch "
                    f"{expected_arch}: expected {archive_name(expected_arch)}"
                )
        else:
            expected_arch = inferred_arch
        expected_archive_name = archive_name(expected_arch)
        expected_root = kit_root_name(expected_arch)
        expected_checksum_name = f"{expected_archive_name}.sha256"
    checksum = Path(f"{archive}.sha256")
    if archive.name != expected_archive_name:
        raise RuntimeError(
            f"archive name mismatch: got {archive.name!r}, "
            f"expected {expected_archive_name!r}"
        )
    if not archive.is_file():
        raise RuntimeError(f"release archive not found: {archive}")
    if not checksum.is_file():
        raise RuntimeError(f"checksum file not found: {checksum}")
    if checksum.name != expected_checksum_name:
        raise RuntimeError(
            f"checksum file name mismatch: got {checksum.name!r}, "
            f"expected {expected_checksum_name!r}"
        )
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
        expected_prefix = f"{expected_root}/"
        if not all(name.startswith(expected_prefix) for name in names):
            raise RuntimeError("archive contains an unexpected root path")
        for name in names:
            _validate_member_name(name, expected_root)
        if any(
            "__pycache__" in name
            or name.endswith(".pyc")
            or "/tests/" in f"/{name}"
            or name.startswith(f"{expected_prefix}tools/")
            or name.startswith(f"{expected_prefix}fixtures/")
            for name in names
        ):
            raise RuntimeError("archive contains development-only files")

    single_helper_path: Path | None = None
    universal_helpers: dict[str, Path] = {}
    if universal:
        assert helper_x86_64 is not None
        assert helper_aarch64 is not None
        for arch_name, helper_arg in (
            ("x86_64", helper_x86_64),
            ("aarch64", helper_aarch64),
        ):
            candidate = Path(helper_arg)
            read_helper_file(
                candidate,
                expected_arch=arch_name,
                label=(
                    f"provided {arch_name} rebuild Layer Shell helper"
                ),
            )
            universal_helpers[arch_name] = candidate
    elif helper is not None:
        assert expected_arch is not None
        single_helper_path = Path(helper)
        read_helper_file(
            single_helper_path,
            expected_arch=expected_arch,
            label="provided rebuild Layer Shell helper",
        )
    elif expected_arch != host_arch():
        raise RuntimeError(
            f"checking/rebuilding {expected_arch} archive on "
            f"{host_arch()} requires --helper"
        )

    with tempfile.TemporaryDirectory(
        prefix="coinpaper-release-check-"
    ) as tmp:
        temporary = Path(tmp)
        kit_root = _extract_archive(
            archive, temporary / "kit", expected_root
        )
        manifest = verify_kit(kit_root)
        if manifest["kit"] != KIT_NAME:
            raise RuntimeError("manifest kit name mismatch")
        if manifest["kit_version"] != KIT_VERSION:
            raise RuntimeError(
                "manifest kit_version mismatch: "
                f"{manifest['kit_version']!r} != {KIT_VERSION!r}"
            )
        source = kit_root / HELPER_SOURCE_PATH
        if not source.is_file():
            raise RuntimeError(
                f"release kit is missing {HELPER_SOURCE_PATH}"
            )
        source_bytes = source.read_bytes()
        if universal:
            if manifest["schema"] != MANIFEST_SCHEMA_V3:
                raise RuntimeError(
                    "universal release kit manifest must use schema 3; "
                    f"got schema {manifest['schema']!r}"
                )
            expected_helpers = {
                arch_name: universal_helper_path(
                    arch_name, source_bytes
                )
                for arch_name in ("x86_64", "aarch64")
            }
            expected_architectures = {
                arch_name: {"helper": helper_rel}
                for arch_name, helper_rel in expected_helpers.items()
            }
            if manifest.get("architectures") != expected_architectures:
                raise RuntimeError(
                    "universal manifest architectures mismatch: expected "
                    f"{expected_architectures!r}, got "
                    f"{manifest.get('architectures')!r}"
                )
            for arch_name, helper_rel in expected_helpers.items():
                candidate = kit_root / helper_rel
                if not candidate.is_file():
                    raise RuntimeError(
                        f"release kit is missing {arch_name} helper "
                        f"{helper_rel}"
                    )
                read_helper_file(
                    candidate,
                    expected_arch=arch_name,
                    label=(
                        f"release kit {arch_name} Layer Shell helper"
                    ),
                )
            allowed_zip_helpers = {
                f"{expected_root}/{helper_rel}"
                for helper_rel in expected_helpers.values()
            }
        else:
            assert expected_arch is not None
            if manifest["schema"] != MANIFEST_SCHEMA_V2:
                raise RuntimeError(
                    "release kit manifest must use schema 2 with arch; "
                    f"got schema {manifest['schema']!r}"
                )
            if manifest.get("arch") != expected_arch:
                raise RuntimeError(
                    "manifest arch mismatch: expected "
                    f"{expected_arch!r}, got {manifest.get('arch')!r}"
                )
            helper_rel = helper_relative_path(source_bytes)
            helper_path = kit_root / helper_rel
            if not helper_path.is_file():
                raise RuntimeError(
                    f"release kit is missing helper {helper_rel}"
                )
            read_helper_file(
                helper_path,
                expected_arch=expected_arch,
                label="release kit Layer Shell helper",
            )
            allowed_zip_helpers = {
                f"{expected_root}/{helper_rel}"
            }
        unexpected_libraries = sorted(
            name
            for name in names
            if ".so" in Path(name).name
            and name not in allowed_zip_helpers
        )
        if unexpected_libraries:
            raise RuntimeError(
                "release kit contains unexpected shared libraries: "
                + ", ".join(unexpected_libraries)
            )
        for relative, source_file in (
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
            if path.read_bytes() != source_file.read_bytes():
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
            if path.read_bytes() != (
                PROJECT_ROOT / relative
            ).read_bytes():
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
        rebuild_command = [
            sys.executable,
            "-B",
            str(PROJECT_ROOT / "tools" / "build-install-kit.py"),
            "--core-repo",
            str(core_repo),
            "--output-dir",
            str(second_output),
        ]
        if universal:
            rebuild_command.append("--universal")
            for arch_name in ("x86_64", "aarch64"):
                raw_helper = universal_helpers[arch_name]
                rebuild_helper = (
                    raw_helper
                    if raw_helper.is_absolute()
                    else Path.cwd() / raw_helper
                )
                rebuild_command.extend(
                    [
                        f"--helper-{arch_name}",
                        str(rebuild_helper),
                    ]
                )
        else:
            assert expected_arch is not None
            rebuild_command.extend(["--arch", expected_arch])
            if single_helper_path is not None:
                rebuild_helper = (
                    single_helper_path
                    if single_helper_path.is_absolute()
                    else Path.cwd() / single_helper_path
                )
                rebuild_command.extend(
                    ["--helper", str(rebuild_helper)]
                )
        result = subprocess.run(
            rebuild_command,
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
            raise RuntimeError(
                "second kit build produced unexpected files"
            )
        if rebuilt.read_bytes() != archive.read_bytes():
            raise RuntimeError(
                "reproducibility failure: repeated ZIP build differs"
            )
        if rebuilt_checksum.read_bytes() != checksum.read_bytes():
            raise RuntimeError(
                "reproducibility failure: repeated checksum differs"
            )

    mode_label = (
        "universal x86_64+aarch64" if universal else expected_arch
    )
    return (
        f"Release kit verified: {archive.name} ({mode_label}), "
        f"SHA-256 {digest}, {len(names)} entries, "
        f"{len(manifest['files'])} manifest files"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive",
        type=Path,
        default=None,
        help=(
            "release ZIP (default: dist/ for single builds, "
            "dist/universal/ for --universal)"
        ),
    )
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=DEFAULT_CORE_REPO,
        help="path to the Core Git repository (default: ../coinpaper-core)",
    )
    parser.add_argument(
        "--arch",
        choices=SUPPORTED_ARCHITECTURES,
        default=None,
        help="expected target architecture (default: from archive name)",
    )
    parser.add_argument(
        "--helper",
        type=Path,
        default=None,
        help="prebuilt Layer Shell helper ELF for reproducible ARM checks",
    )
    parser.add_argument(
        "--universal",
        action="store_true",
        help="verify the universal x86_64+aarch64 release kit",
    )
    parser.add_argument(
        "--helper-x86_64",
        type=Path,
        default=None,
        help="prebuilt x86_64 helper ELF for --universal",
    )
    parser.add_argument(
        "--helper-aarch64",
        type=Path,
        default=None,
        help="prebuilt aarch64 helper ELF for --universal",
    )
    args = parser.parse_args(argv)
    try:
        archive = (
            args.archive
            if args.archive is not None
            else _default_archive(args.universal)
        )
        print(
            check_release_kit(
                archive,
                args.core_repo,
                arch=args.arch,
                helper=args.helper,
                universal=args.universal,
                helper_x86_64=args.helper_x86_64,
                helper_aarch64=args.helper_aarch64,
            )
        )
    except Exception as error:
        print(f"check-release-kit: error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
