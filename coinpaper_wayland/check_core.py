"""Verify core.lock, Core tag provenance and W3 compatibility in isolation."""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from .core import (
    CORE_COMMIT,
    CORE_LOCK_PATH,
    CORE_TAG,
    W3_CORE_COMMIT,
    W3_CORE_TAG,
    CoreExportError,
    CoreLock,
    export_core,
    load_core_lock,
    verify_exported_runtime,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"


def count_files(directory: Path) -> int:
    return sum(1 for path in directory.rglob("*") if path.is_file())


def run_check(
    core_repo: Path,
    lock_path: Path = CORE_LOCK_PATH,
) -> CoreLock:
    lock = load_core_lock(lock_path)
    if (lock.tag, lock.commit) != (CORE_TAG, CORE_COMMIT):
        raise CoreExportError(
            "core.lock pin does not match CORE_TAG/CORE_COMMIT constants"
        )
    with tempfile.TemporaryDirectory(prefix="coinpaper-core-check-") as temporary:
        root = Path(temporary)
        locked_dir = export_core(
            core_repo,
            root / "core",
            lock_path=lock_path,
        )
        verify_exported_runtime(locked_dir, lock)
        w3_dir = export_core(
            core_repo,
            root / "w3-core",
            tag=W3_CORE_TAG,
            commit=W3_CORE_COMMIT,
        )
        if count_files(w3_dir) == 0:
            raise CoreExportError("W3 Core export is empty")
    return lock


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=DEFAULT_CORE_REPO,
        help="path to the Core Git repository (default: ../coinpaper-core)",
    )
    parser.add_argument(
        "--lock",
        type=Path,
        default=CORE_LOCK_PATH,
        help="path to core.lock (default: repository core.lock)",
    )
    args = parser.parse_args(argv)
    try:
        lock = run_check(args.core_repo, args.lock)
    except (CoreExportError, OSError, RuntimeError) as error:
        print(f"CORE CHECK FAILED: {error}", flush=True)
        return 1
    print(
        f"Core {lock.tag} {lock.commit}: {len(lock.files)} files, "
        f"{len(lock.licenses)} licenses/attribution verified",
        flush=True,
    )
    print(
        f"W3 compatibility Core {W3_CORE_TAG} {W3_CORE_COMMIT}: verified",
        flush=True,
    )
    print("CORE CHECK PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
