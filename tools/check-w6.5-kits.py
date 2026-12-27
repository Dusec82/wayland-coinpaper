#!/usr/bin/env python3
"""Verify W6.5 live kit manifests, checksums, Core pins and Git objects."""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from coinpaper_wayland.live_kit import (
    W3_KIT_PROFILE,
    W65_KIT_PROFILE,
    LiveKitError,
    sha256_file,
    verify_archive,
    verify_checksum_file,
)

DEFAULT_CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "dist"
W65_CHECKSUM = "coinpaper-wayland-w6.5-kits.sha256"
W65_ARCHIVES = (
    "coinpaper-wayland-w6.5-hyprland-kit.zip",
    "coinpaper-wayland-w6.5-niri-kit.zip",
)
W3_CHECKSUM = "coinpaper-wayland-w3-kits.sha256"
W3_ARCHIVES = (
    "coinpaper-wayland-w3-hyprland-kit.zip",
    "coinpaper-wayland-w3-niri-kit.zip",
)
W3_ARCHIVE_SHA256 = {
    "coinpaper-wayland-w3-hyprland-kit.zip": (
        "b79ba1bd28247eb8b82c0782b0cc758972a5faffcf5c62c2fdabe42907cfdbd5"
    ),
    "coinpaper-wayland-w3-niri-kit.zip": (
        "e8cd4d6a466ce3626c7221ec747dca9cbc3608885bc42aee9c7d959d07992e5f"
    ),
    W3_CHECKSUM: (
        "394f58587bdb1767de3719ecd45a8cf53861c4bd5d7489578780c7f7c8e0854b"
    ),
}


def _verify_w65_archive_matches_repo(
    archive_path: Path,
    target: str,
    repo_root: Path,
) -> None:
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        root_prefix = f"coinpaper-wayland-w6.5-{target}-kit/"
        repo_package = repo_root / "coinpaper_wayland"
        expected_package = {
            f"coinpaper_wayland/{path.relative_to(repo_package).as_posix()}"
            for path in repo_package.rglob("*")
            if path.is_file()
            and "__pycache__" not in path.relative_to(repo_package).parts
            and path.suffix != ".pyc"
        }
        actual_package = {
            name[len(root_prefix):]
            for name in names
            if name.startswith(root_prefix + "coinpaper_wayland/")
            and not name.endswith("/")
        }
        if actual_package != expected_package:
            raise LiveKitError(
                f"kit {target} package file set differs from repository"
            )
        for relative in sorted(expected_package):
            data = archive.read(root_prefix + relative)
            if data != (repo_root / relative).read_bytes():
                raise LiveKitError(
                    f"kit {target} package file differs from repository: "
                    f"{relative}"
                )
        for repo_relative, kit_relative in (
            ("fixtures/btc_24h.json", "fixtures/btc_24h.json"),
            ("core.lock", "core.lock"),
            (
                f"kits/w6.5/{target}/README.md",
                "README.md",
            ),
            (
                f"kits/w6.5/{target}/README.ru.md",
                "README.ru.md",
            ),
            (
                f"kits/w6.5/{target}/run-live-check.sh",
                "run-live-check.sh",
            ),
        ):
            if archive.read(root_prefix + kit_relative) != (
                repo_root / repo_relative
            ).read_bytes():
                raise LiveKitError(
                    f"kit {target} differs from repository: {kit_relative}"
                )


def _verify_w65(
    output_dir: Path,
    core_repo: Path,
) -> None:
    checksum_path = output_dir / W65_CHECKSUM
    entries = verify_checksum_file(
        checksum_path,
        output_dir,
        set(W65_ARCHIVES),
    )
    for name in W65_ARCHIVES:
        target = "hyprland" if "hyprland" in name else "niri"
        details = verify_archive(
            output_dir / name,
            W65_KIT_PROFILE,
            expected_sha256=entries[name],
            target=target,
            core_repo=core_repo,
            core_repo_lock_path=PROJECT_ROOT / "core.lock",
        )
        _verify_w65_archive_matches_repo(
            output_dir / name,
            target,
            PROJECT_ROOT,
        )
        print(
            f"PASS W6.5 {name}: sha256 {details['sha256']}, "
            f"core {details['kit']['core']['tag']} "
            f"{details['kit']['core']['commit']}, "
            f"version {details['kit']['kit_version']}, "
            f"{len(details['manifest']['files'])} manifest files, "
            "Core Git objects verified"
        )


def _verify_w3_history(output_dir: Path, core_repo: Path) -> None:
    checksum_path = output_dir / W3_CHECKSUM
    if not checksum_path.is_file():
        raise LiveKitError(f"W3 historical checksum missing: {checksum_path}")
    for name in (*W3_ARCHIVES, W3_CHECKSUM):
        expected = W3_ARCHIVE_SHA256[name]
        actual = sha256_file(output_dir / name)
        if actual != expected:
            raise LiveKitError(
                f"historical W3 file changed: {name} ({actual} != {expected})"
            )
    entries = verify_checksum_file(
        checksum_path,
        output_dir,
        set(W3_ARCHIVES),
    )
    for name in W3_ARCHIVES:
        target = "hyprland" if "hyprland" in name else "niri"
        details = verify_archive(
            output_dir / name,
            W3_KIT_PROFILE,
            expected_sha256=entries[name],
            target=target,
            core_repo=core_repo,
        )
        print(
            f"PASS W3 historical {name}: sha256 {details['sha256']} "
            "unchanged, core v0.1.0 Git objects verified"
        )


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
        help="directory containing built live kits",
    )
    parser.add_argument(
        "--check-w3-history",
        action="store_true",
        help="also verify unchanged historical W3 archives and Core v0.1.0",
    )
    args = parser.parse_args(argv)
    try:
        _verify_w65(args.output_dir, args.core_repo)
        if args.check_w3_history:
            _verify_w3_history(args.output_dir, args.core_repo)
    except (
        OSError,
        ValueError,
        RuntimeError,
        LiveKitError,
    ) as error:
        print(f"check-w6.5-kits: error: {error}", file=sys.stderr)
        return 1
    print("W6.5 LIVE KITS VERIFIED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
