#!/usr/bin/env python3
"""Build standalone W3 live verification kits for Hyprland and Niri."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from coinpaper_wayland.core import (
    W3_CORE_COMMIT as CORE_COMMIT,
    W3_CORE_TAG as CORE_TAG,
    export_core,
)
from coinpaper_wayland.live_check import KIT_VERSION

DIST_DIR = PROJECT_ROOT / "dist"
SOURCE_DIR = PROJECT_ROOT / "coinpaper_wayland"
FIXTURE = PROJECT_ROOT / "fixtures" / "btc_24h.json"
CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
TARGETS = ("hyprland", "niri")
ZIP_TIMESTAMP = (2026, 12, 20, 0, 0, 0)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_package(destination: Path) -> None:
    for source in sorted(SOURCE_DIR.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(SOURCE_DIR)
        if "__pycache__" in relative.parts or source.suffix == ".pyc":
            continue
        target = destination / "coinpaper_wayland" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def write_manifest(core_dir: Path) -> None:
    files = {}
    for path in sorted(core_dir.rglob("*")):
        if not path.is_file() or path.name == "core-manifest.json":
            continue
        files[str(path.relative_to(core_dir))] = sha256_file(path)
    manifest = {
        "tag": CORE_TAG,
        "commit": CORE_COMMIT,
        "files": files,
    }
    (core_dir / "core-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def add_to_zip(archive: zipfile.ZipFile, path: Path, arcname: str, mode: int) -> None:
    info = zipfile.ZipInfo(arcname, date_time=ZIP_TIMESTAMP)
    info.external_attr = (mode & 0xFFFF) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    with path.open("rb") as source, archive.open(info, "w") as target:
        shutil.copyfileobj(source, target)


def build_kit(target: str, core_dir: Path) -> Path:
    name = f"coinpaper-wayland-w3-{target}-kit"
    kit_source = PROJECT_ROOT / "kits" / target
    with tempfile.TemporaryDirectory(prefix=f"{name}-") as temporary:
        staging = Path(temporary) / name
        staging.mkdir(parents=True)
        copy_package(staging)
        shutil.copytree(core_dir, staging / "core")
        (staging / "fixtures").mkdir()
        shutil.copy2(FIXTURE, staging / "fixtures" / "btc_24h.json")
        for filename in ("run-live-check.sh", "README.md", "README.ru.md"):
            shutil.copy2(kit_source / filename, staging / filename)
        os.chmod(staging / "run-live-check.sh", 0o755)
        metadata = {
            "name": name,
            "target": target,
            "kit_version": KIT_VERSION,
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "core": {
                "tag": CORE_TAG,
                "commit": CORE_COMMIT,
                "files": len(
                    json.loads(
                        (staging / "core" / "core-manifest.json").read_text(
                            encoding="utf-8"
                        )
                    )["files"]
                ),
            },
            "engine_sha256": sha256_file(
                staging / "coinpaper_wayland" / "engine.py"
            ),
            "fixture_sha256": sha256_file(
                staging / "fixtures" / "btc_24h.json"
            ),
        }
        (staging / "kit.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        DIST_DIR.mkdir(parents=True, exist_ok=True)
        archive_path = DIST_DIR / f"{name}.zip"
        temporary_zip = DIST_DIR / f".{name}.zip.tmp"
        entries = sorted(
            path for path in staging.rglob("*") if path.is_file()
        )
        try:
            with zipfile.ZipFile(
                temporary_zip, "w", compression=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            ) as archive:
                for path in entries:
                    relative = path.relative_to(staging)
                    arcname = str(Path(name) / relative)
                    mode = 0o100755 if path.suffix == ".sh" else 0o100644
                    add_to_zip(archive, path, arcname, mode)
            os.replace(temporary_zip, archive_path)
        finally:
            if temporary_zip.exists():
                temporary_zip.unlink()
        return archive_path


def main() -> int:
    if not FIXTURE.is_file():
        print(f"fixture missing: {FIXTURE}", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="coinpaper-kit-core-") as temporary:
        core_dir = export_core(
            CORE_REPO,
            Path(temporary) / "core",
            tag=CORE_TAG,
            commit=CORE_COMMIT,
        )
        write_manifest(core_dir)
        archives = [build_kit(target, core_dir) for target in TARGETS]
    checksums = DIST_DIR / "coinpaper-wayland-w3-kits.sha256"
    checksums.write_text(
        "".join(
            f"{sha256_file(archive)}  {archive.name}\n" for archive in archives
        ),
        encoding="utf-8",
    )
    for archive in archives:
        print(f"{archive} ({archive.stat().st_size} bytes)")
        print(f"  sha256 {sha256_file(archive)}")
    print(f"checksums: {checksums}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
