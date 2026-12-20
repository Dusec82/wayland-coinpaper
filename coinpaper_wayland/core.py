"""Export the pinned Coinpaper Core runtime from Git objects."""

from __future__ import annotations

import subprocess
from pathlib import Path

# Current Core pin for the renderer and W4 checks.
CORE_TAG = "v0.1.1-alpha.2"
CORE_COMMIT = "7c8812ad4e3027c4176538f66d07e3e0ebdb33b7"
# Accepted W3 kits and live runs remain reproducible on the qualified Core.
W3_CORE_TAG = "v0.1.0"
W3_CORE_COMMIT = "923214f2616c45e850d37b888d596a8f38abae88"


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


def export_core(
    core_repo: Path,
    destination: Path,
    *,
    tag: str = CORE_TAG,
    commit: str = CORE_COMMIT,
) -> Path:
    """Verify an annotated Core tag and commit, then export runtime.txt."""
    core_repo = Path(core_repo)
    destination = Path(destination)
    if not core_repo.is_dir():
        raise CoreExportError(f"Core repository not found: {core_repo}")

    tag_ref = f"refs/tags/{tag}"
    tag_type = _git(core_repo, "cat-file", "-t", tag_ref).decode().strip()
    if tag_type != "tag":
        raise CoreExportError(f"{tag} must be an annotated tag, got {tag_type!r}")
    resolved = _git(core_repo, "rev-parse", "--verify", f"{tag_ref}^{{commit}}").decode().strip()
    if resolved != commit:
        raise CoreExportError(
            f"{tag} resolves to {resolved}, expected {commit}"
        )

    runtime = _git(core_repo, "show", f"{commit}:runtime.txt").decode("utf-8")
    names = [line.strip() for line in runtime.splitlines() if line.strip()]
    if not names:
        raise CoreExportError("runtime.txt is empty")
    for name in names:
        _validate_runtime_name(name)

    destination.mkdir(parents=True, exist_ok=True)
    for name in names:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_git(core_repo, "show", f"{commit}:{name}"))
    return destination
