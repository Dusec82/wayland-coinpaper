"""Export the pinned Coinpaper Core runtime from Git objects."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

# Current Core pin for the renderer and W4 checks.
CORE_TAG = "v0.1.1-alpha.3"
CORE_COMMIT = "3505e9d0f90d9f2d4ef51b6b15a54b395db25bc6"
# Accepted W3 kits and live runs remain reproducible on the qualified Core.
W3_CORE_TAG = "v0.1.0"
W3_CORE_COMMIT = "923214f2616c45e850d37b888d596a8f38abae88"


class CoreExportError(RuntimeError):
    """Raised when Core cannot be verified or exported."""


_QUOTE_MODULES: dict[str, object] = {}
_CITY_MODULES: dict[str, object] = {}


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


def load_core_quotes(core_dir: Path):
    """Load Core scripts/quotes.py from an exported runtime directory."""
    path = Path(core_dir) / "scripts" / "quotes.py"
    if not path.is_file():
        raise FileNotFoundError(f"Core quote module missing: {path}")
    key = str(path.resolve())
    cached = _QUOTE_MODULES.get(key)
    if cached is not None:
        return cached
    name = f"_coinpaper_core_quotes_{len(_QUOTE_MODULES)}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load Core quote module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    _QUOTE_MODULES[key] = module
    return module


def load_core_cities(core_dir: Path):
    """Load Core scripts/cities.py from an exported runtime directory."""
    path = Path(core_dir) / "scripts" / "cities.py"
    if not path.is_file():
        raise FileNotFoundError(f"Core city module missing: {path}")
    key = str(path.resolve())
    cached = _CITY_MODULES.get(key)
    if cached is not None:
        return cached
    name = f"_coinpaper_core_cities_{len(_CITY_MODULES)}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load Core city module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    _CITY_MODULES[key] = module
    return module
