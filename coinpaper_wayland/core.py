"""Export the pinned Coinpaper Core runtime from Git objects."""

from __future__ import annotations

import subprocess
from pathlib import Path

CORE_TAG = "v0.1.0"
CORE_COMMIT = "923214f2616c45e850d37b888d596a8f38abae88"


class CoreExportError(RuntimeError):
    """Raised when Core cannot be verified or exported."""


def _git(core_repo: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(core_repo), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise CoreExportError(f"git {' '.join(args)} failed: {message}")
    return result.stdout


def _validate_runtime_name(name: str) -> None:
    path = Path(name)
    if not name or path.is_absolute() or ".." in path.parts:
        raise CoreExportError(f"unsafe runtime path: {name!r}")


def export_core(core_repo: Path, destination: Path) -> Path:
    """Verify Core v0.1.0 and write its runtime.txt files to destination."""
    core_repo = Path(core_repo)
    destination = Path(destination)
    if not core_repo.is_dir():
        raise CoreExportError(f"Core repository not found: {core_repo}")

    tag_ref = f"refs/tags/{CORE_TAG}"
    tag_type = _git(core_repo, "cat-file", "-t", tag_ref).decode().strip()
    if tag_type != "tag":
        raise CoreExportError(f"{CORE_TAG} must be an annotated tag, got {tag_type!r}")
    resolved = _git(core_repo, "rev-parse", "--verify", f"{tag_ref}^{{commit}}").decode().strip()
    if resolved != CORE_COMMIT:
        raise CoreExportError(
            f"{CORE_TAG} resolves to {resolved}, expected {CORE_COMMIT}"
        )

    runtime = _git(core_repo, "show", f"{CORE_COMMIT}:runtime.txt").decode("utf-8")
    names = [line.strip() for line in runtime.splitlines() if line.strip()]
    if not names:
        raise CoreExportError("runtime.txt is empty")
    for name in names:
        _validate_runtime_name(name)

    destination.mkdir(parents=True, exist_ok=True)
    for name in names:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_git(core_repo, "show", f"{CORE_COMMIT}:{name}"))
    return destination
