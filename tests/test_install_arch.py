"""Autonomous architecture tests for install, update and uninstall.

These tests build kits in TemporaryDirectory from tracked repository files and
use EXPLICITLY SYNTHETIC ELF headers for helpers and test Python paths. The
synthetic ELF files are only read as bytes; they are never executed or loaded.
Qt/probe loading and Core export verification are replaced by narrow test
doubles so the tests work without dist, network or the Core repository.

Native tests use the actual host architecture and real sys.executable.
Simulated ARM tests explicitly patch ``helper_arch.host_arch`` and are kept
in a separate class so ARM modeling is not confused with native checks.
"""

from __future__ import annotations

import builtins
import contextlib
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from coinpaper_wayland import core, delivery, helper_arch, installer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NATIVE_ARCH = helper_arch.host_arch()
OTHER_ARCH = "aarch64" if NATIVE_ARCH == "x86_64" else "x86_64"
TRACKED_KIT_FILES = {
    "install.py": "install.py",
    "install.sh": "install.sh",
    "uninstall.sh": "uninstall.sh",
    "launch.py": "launch.py",
    delivery.DESKTOP_NAME: f"packaging/{delivery.DESKTOP_NAME}",
    delivery.ICON_KIT_PATH: f"packaging/{delivery.ICON_KIT_PATH}",
    "LICENSE": "LICENSE",
    "THIRD_PARTY_NOTICES.md": "THIRD_PARTY_NOTICES.md",
    "core.lock": "core.lock",
    "coinpaper_wayland/__init__.py": "coinpaper_wayland/__init__.py",
    "coinpaper_wayland/application.py": "coinpaper_wayland/application.py",
    "coinpaper_wayland/delivery.py": "coinpaper_wayland/delivery.py",
    "coinpaper_wayland/installer.py": "coinpaper_wayland/installer.py",
    "coinpaper_wayland/native/layershell_helper.cpp": (
        "coinpaper_wayland/native/layershell_helper.cpp"
    ),
}
HELPER_SOURCE_REL = "coinpaper_wayland/native/layershell_helper.cpp"
HELPER_DIR_REL = ".local/coinpaper-wayland"
HELPER_PREFIX = "liblayershell_helper_"
PROBE_VERSIONS = {"pyside6": "6.12.1", "qt": "6.12.1"}


def _synthetic_elf_header(
    machine: int,
    *,
    elf_type: int = 3,
    magic: bytes = b"\x7fELF",
) -> bytes:
    """Return an EXPLICITLY SYNTHETIC ELF64 LE header; never executed/loaded."""
    ident = bytearray(16)
    ident[:4] = magic
    ident[4] = 2  # ELFCLASS64
    ident[5] = 1  # ELFDATA2LSB
    ident[6] = 1  # EV_CURRENT
    ident[7] = 0
    header = struct.pack(
        "<16sHHIQQQIHHHHHH",
        bytes(ident),
        elf_type,
        machine,
        1,  # EV_CURRENT
        0, 0, 0, 0, 64, 0, 0, 0, 0, 0,
    )
    assert len(header) == 64
    return header


# EXPLICITLY SYNTHETIC fixtures; only bytes, never executed or loaded.
SYNTHETIC_X86_64_ELF = _synthetic_elf_header(62)
SYNTHETIC_AARCH64_ELF = _synthetic_elf_header(183)
SYNTHETIC_ELF_BY_ARCH = {
    "x86_64": SYNTHETIC_X86_64_ELF,
    "aarch64": SYNTHETIC_AARCH64_ELF,
}
SYNTHETIC_MACHINE_BY_ARCH = {"x86_64": 62, "aarch64": 183}


def _expected_helper_rel(kit: Path) -> str:
    source = (kit / HELPER_SOURCE_REL).read_bytes()
    digest = hashlib.sha256(source).hexdigest()[:16]
    return f"{HELPER_DIR_REL}/{HELPER_PREFIX}{digest}.so"


def _make_kit(
    directory: Path,
    *,
    arch: str = NATIVE_ARCH,
    schema: int = 2,
    helper_bytes: bytes | None = None,
    overrides: dict[str, bytes] | None = None,
    extra_files: dict[str, bytes] | None = None,
) -> Path:
    kit = Path(directory) / "kit"
    kit.mkdir(parents=True)
    for relative, source_relative in TRACKED_KIT_FILES.items():
        source = PROJECT_ROOT / source_relative
        if not source.is_file():
            raise AssertionError(
                f"tracked fixture file missing: {source_relative}"
            )
        target = kit / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    for relative, data in (overrides or {}).items():
        target = kit / relative
        if not target.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    for relative, data in (extra_files or {}).items():
        target = kit / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        os.chmod(target, 0o644)
    helper = kit / _expected_helper_rel(kit)
    helper.parent.mkdir(parents=True, exist_ok=True)
    helper.write_bytes(
        helper_bytes
        if helper_bytes is not None
        else SYNTHETIC_ELF_BY_ARCH[arch]
    )
    manifest = delivery.build_manifest(
        kit,
        schema=schema,
        arch=arch if schema == 2 else None,
    )
    delivery.write_manifest(kit, manifest)
    return kit


def _universal_helper_rel(kit: Path, arch: str) -> str:
    source = (kit / HELPER_SOURCE_REL).read_bytes()
    return delivery.universal_helper_path(arch, source)


def _installed_helper_rel() -> str:
    source = (PROJECT_ROOT / HELPER_SOURCE_REL).read_bytes()
    digest = hashlib.sha256(source).hexdigest()[:16]
    return f"{HELPER_DIR_REL}/{HELPER_PREFIX}{digest}.so"


def _make_universal_kit(
    directory: Path,
    *,
    x86_helper: bytes | None = None,
    aarch64_helper: bytes | None = None,
    overrides: dict[str, bytes] | None = None,
) -> Path:
    kit = Path(directory) / "kit"
    kit.mkdir(parents=True)
    for relative, source_relative in TRACKED_KIT_FILES.items():
        source_file = PROJECT_ROOT / source_relative
        if not source_file.is_file():
            raise AssertionError(
                f"tracked fixture file missing: {source_relative}"
            )
        target = kit / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_file, target)
    for relative, data in (overrides or {}).items():
        target = kit / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        os.chmod(target, 0o644)
    helpers = {
        "x86_64": (
            x86_helper
            if x86_helper is not None
            else SYNTHETIC_X86_64_ELF
        ),
        "aarch64": (
            aarch64_helper
            if aarch64_helper is not None
            else SYNTHETIC_AARCH64_ELF
        ),
    }
    for arch_name, data in helpers.items():
        helper = kit / _universal_helper_rel(kit, arch_name)
        helper.parent.mkdir(parents=True, exist_ok=True)
        helper.write_bytes(data)
    manifest = delivery.build_manifest(kit, schema=3)
    delivery.write_manifest(kit, manifest)
    return kit


def _assert_universal_installed(
    case: unittest.TestCase,
    target: Path,
    arch: str,
) -> tuple[dict, dict]:
    manifest_raw = (target / "manifest.json").read_bytes()
    manifest = delivery.load_manifest(target / "manifest.json")
    case.assertEqual(manifest["schema"], 2)
    case.assertEqual(manifest["arch"], arch)
    case.assertNotIn("architectures", manifest)
    helper_paths = [
        entry["path"]
        for entry in manifest["files"]
        if ".so" in Path(entry["path"]).name
    ]
    installed_helper = _installed_helper_rel()
    case.assertEqual(helper_paths, [installed_helper])
    helper_dir = target / HELPER_DIR_REL
    entries = sorted(helper_dir.iterdir())
    case.assertEqual(
        [entry.name for entry in entries],
        [Path(installed_helper).name],
    )
    case.assertTrue(all(entry.is_file() for entry in entries))
    case.assertEqual(
        (helper_dir / Path(installed_helper).name).read_bytes(),
        SYNTHETIC_ELF_BY_ARCH[arch],
    )
    case.assertFalse(
        (helper_dir / OTHER_ARCH).exists() or (
            helper_dir / "x86_64"
        ).exists() or (helper_dir / "aarch64").exists()
    )
    metadata = _read_json(target / "install.json")
    case.assertEqual(metadata["schema"], 2)
    case.assertEqual(metadata["arch"], arch)
    case.assertEqual(
        metadata["manifest_sha256"],
        hashlib.sha256(manifest_raw).hexdigest(),
    )
    case.assertEqual(
        installer._validate_install_metadata(
            metadata, manifest, manifest_raw
        ),
        metadata["python"],
    )
    return manifest, metadata


def _synthetic_python(path: Path, arch: str) -> Path:
    """SYNTHETIC Python ELF fixture; tests patch probe, never execute it."""
    path.write_bytes(
        _synthetic_elf_header(
            SYNTHETIC_MACHINE_BY_ARCH[arch]
        )
    )
    os.chmod(path, 0o644)
    return path


@contextlib.contextmanager
def _isolated_env():
    with tempfile.TemporaryDirectory(
        prefix="arm56-install-arch-"
    ) as temporary:
        base = Path(temporary)
        paths = {}
        for name in ("home", "data", "config", "cache", "state", "cwd"):
            path = base / name
            path.mkdir()
            paths[name] = path
        runtime = base / "run"
        runtime.mkdir(mode=0o700)
        env = {
            "HOME": str(paths["home"]),
            "XDG_DATA_HOME": str(paths["data"]),
            "XDG_CONFIG_HOME": str(paths["config"]),
            "XDG_CACHE_HOME": str(paths["cache"]),
            "XDG_STATE_HOME": str(paths["state"]),
            "XDG_RUNTIME_DIR": str(runtime),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONDONTWRITEBYTECODE": "1",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path="
            + str(base / "no-session-bus"),
        }
        yield base, env


@contextlib.contextmanager
def _runtime_patches(
    *,
    host_arch: str | None = None,
    probe: MagicMock | None = None,
):
    if probe is None:
        probe = MagicMock(return_value=dict(PROBE_VERSIONS))
    with patch.object(core, "verify_exported_runtime"), patch.object(
        installer, "_probe_python", probe
    ):
        if host_arch is not None:
            with patch.object(
                installer.helper_arch,
                "host_arch",
                return_value=host_arch,
            ):
                yield probe
        else:
            yield probe


def _unexpected_probe() -> MagicMock:
    return MagicMock(
        side_effect=AssertionError("probe/.so load must not run")
    )


def _snapshot_tree(root: Path) -> dict[str, tuple[object, ...]]:
    result: dict[str, tuple[object, ...]] = {}
    if not os.path.lexists(root):
        return result
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            result[relative] = ("symlink", os.readlink(path))
        elif stat.S_ISDIR(info.st_mode):
            result[relative] = ("dir", stat.S_IMODE(info.st_mode))
        elif stat.S_ISREG(info.st_mode):
            result[relative] = (
                "file",
                path.read_bytes(),
                stat.S_IMODE(info.st_mode),
            )
        else:
            result[relative] = ("other", info.st_mode)
    return result


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_metadata_schema1(install_dir: Path) -> dict:
    path = install_dir / "install.json"
    metadata = _read_json(path)
    metadata["schema"] = 1
    metadata.pop("arch", None)
    path.write_text(
        json.dumps(
            metadata,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    os.chmod(path, 0o644)
    return metadata


def _rewrite_existing_helper_arch(install_dir: Path, header: bytes) -> None:
    helper_rel = _expected_helper_rel(install_dir)
    (install_dir / helper_rel).write_bytes(header)
    manifest_path = install_dir / "manifest.json"
    manifest = delivery.load_manifest(manifest_path)
    for entry in manifest["files"]:
        if entry["path"] == helper_rel:
            entry["size"] = len(header)
            entry["sha256"] = hashlib.sha256(header).hexdigest()
            break
    else:
        raise AssertionError("helper entry missing from manifest")
    delivery.write_manifest(install_dir, manifest)
    manifest_bytes = manifest_path.read_bytes()
    metadata_path = install_dir / "install.json"
    metadata = _read_json(metadata_path)
    metadata["manifest_sha256"] = hashlib.sha256(
        manifest_bytes
    ).hexdigest()
    metadata_path.write_text(
        json.dumps(
            metadata,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o644)


def _assert_clean_install_area(case: unittest.TestCase, env: dict[str, str]) -> None:
    case.assertFalse(installer.install_dir(env).exists())
    case.assertFalse(installer.launcher_path(env).exists())
    case.assertFalse(
        (Path(env["HOME"]) / ".local" / "bin").exists()
    )
    case.assertEqual(
        list(
            Path(env["XDG_DATA_HOME"]).glob(
                ".coinpaper-wayland.install-*"
            )
        ),
        [],
    )
    case.assertFalse(_lock_path(env).exists())


def _lock_path(env: dict[str, str]) -> Path:
    return (
        Path(env["XDG_RUNTIME_DIR"]) / "coinpaper-wayland.sock.lock"
    )


def _lock_snapshot(lock: Path) -> tuple[bytes, int, int, int]:
    info = lock.stat()
    return (
        lock.read_bytes(),
        stat.S_IMODE(info.st_mode),
        info.st_mtime_ns,
        info.st_ino,
    )


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


class NativeInstallArchitectureTests(unittest.TestCase):
    """Native host/real-Python checks (no ARM host simulation)."""

    def test_install_schema2_writes_schema2_metadata_with_arch(self) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm56-kit-schema2-"
        ) as kdir:
            kit = _make_kit(Path(kdir), arch=NATIVE_ARCH, schema=2)
            with _runtime_patches() as probe:
                target = installer.install_kit(
                    kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            self.assertEqual(target, installer.install_dir(env))
            metadata = _read_json(target / "install.json")
            self.assertEqual(metadata["schema"], 2)
            self.assertEqual(metadata["arch"], NATIVE_ARCH)
            manifest = delivery.load_manifest(target / "manifest.json")
            self.assertEqual(manifest["schema"], 2)
            self.assertEqual(manifest["arch"], NATIVE_ARCH)
            self.assertEqual(probe.call_count, 1)
            self.assertTrue(installer.launcher_path(env).is_symlink())

    @unittest.skipUnless(
        NATIVE_ARCH == "x86_64",
        "legacy schema 1 is the released x86_64 contract",
    )
    def test_install_schema1_x86_writes_schema2_metadata_with_arch(self) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm56-kit-schema1-"
        ) as kdir:
            kit = _make_kit(Path(kdir), arch="x86_64", schema=1)
            with _runtime_patches():
                target = installer.install_kit(
                    kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            manifest = delivery.load_manifest(target / "manifest.json")
            self.assertEqual(manifest["schema"], 1)
            self.assertNotIn("arch", manifest)
            metadata = _read_json(target / "install.json")
            self.assertEqual(metadata["schema"], 2)
            self.assertEqual(metadata["arch"], "x86_64")

    def test_host_mismatch_install_and_update_before_side_effects(self) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm56-host-mismatch-"
        ) as kdir:
            root = Path(kdir)
            native_kit = _make_kit(
                root / "native", arch=NATIVE_ARCH, schema=2
            )
            foreign_kit = _make_kit(
                root / "foreign", arch=OTHER_ARCH, schema=2
            )
            probe = _unexpected_probe()
            with _runtime_patches(probe=probe):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.install_kit(
                        foreign_kit,
                        env=env,
                        python=sys.executable,
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn("host architecture mismatch", message)
            self.assertIn(NATIVE_ARCH, message)
            self.assertIn(OTHER_ARCH, message)
            probe.assert_not_called()
            _assert_clean_install_area(self, env)

            with _runtime_patches():
                target = installer.install_kit(
                    native_kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            snapshot = _snapshot_tree(target)
            probe = _unexpected_probe()
            with _runtime_patches(probe=probe):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.update_kit(
                        foreign_kit,
                        env=env,
                        python=sys.executable,
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn("host architecture mismatch", message)
            self.assertIn(NATIVE_ARCH, message)
            self.assertIn(OTHER_ARCH, message)
            probe.assert_not_called()
            self.assertEqual(_snapshot_tree(target), snapshot)
            self.assertFalse(
                _lock_path(env).exists()
            )

    def test_foreign_python_rejected_before_probe_install_and_update(
        self,
    ) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-foreign-python-"
        ) as kdir:
            kit = _make_kit(Path(kdir), arch=NATIVE_ARCH, schema=2)
            foreign_python = _synthetic_python(
                base / "synthetic-foreign-python", OTHER_ARCH
            )
            original_bytes = foreign_python.read_bytes()
            probe = _unexpected_probe()
            with _runtime_patches(probe=probe):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.install_kit(
                        kit,
                        env=env,
                        python=str(foreign_python),
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn("selected Python architecture mismatch", message)
            self.assertIn(NATIVE_ARCH, message)
            self.assertIn(OTHER_ARCH, message)
            probe.assert_not_called()
            self.assertEqual(foreign_python.read_bytes(), original_bytes)
            _assert_clean_install_area(self, env)

            with _runtime_patches():
                target = installer.install_kit(
                    kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            snapshot = _snapshot_tree(target)
            probe = _unexpected_probe()
            with _runtime_patches(probe=probe):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.update_kit(
                        kit,
                        env=env,
                        python=str(foreign_python),
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn("selected Python architecture mismatch", message)
            self.assertIn(NATIVE_ARCH, message)
            self.assertIn(OTHER_ARCH, message)
            probe.assert_not_called()
            self.assertEqual(_snapshot_tree(target), snapshot)

    def test_update_refusals_do_not_create_lock(self) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-no-lock-python-"
        ) as kdir:
            kit = _make_kit(Path(kdir), arch=NATIVE_ARCH, schema=2)
            with _runtime_patches():
                target = installer.install_kit(
                    kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            snapshot = _snapshot_tree(target)
            foreign_python = _synthetic_python(
                base / "synthetic-foreign-python", OTHER_ARCH
            )
            self.assertFalse(_lock_path(env).exists())
            probe = _unexpected_probe()
            with _runtime_patches(probe=probe):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.update_kit(
                        kit,
                        env=env,
                        python=str(foreign_python),
                        output=lambda message: None,
                    )
            self.assertIn(
                "selected Python architecture mismatch",
                str(raised.exception),
            )
            probe.assert_not_called()
            self.assertFalse(_lock_path(env).exists())
            self.assertEqual(_snapshot_tree(target), snapshot)

        with _isolated_env() as (base, env2), tempfile.TemporaryDirectory(
            prefix="arm56-no-lock-existing-"
        ) as kdir:
            # Model an incompatible existing installation on native host.
            external_arch = OTHER_ARCH
            arm_kit = _make_kit(
                Path(kdir) / "arm", arch=external_arch, schema=2
            )
            arm_python = _synthetic_python(
                base / "synthetic-existing-python", external_arch
            )
            with _runtime_patches(host_arch=external_arch):
                target = installer.install_kit(
                    arm_kit,
                    env=env2,
                    python=str(arm_python),
                    output=lambda message: None,
                )
            snapshot = _snapshot_tree(target)
            native_kit = _make_kit(
                Path(kdir) / "native", arch=NATIVE_ARCH, schema=2
            )
            self.assertFalse(_lock_path(env2).exists())
            probe = _unexpected_probe()
            with _runtime_patches(probe=probe):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.update_kit(
                        native_kit,
                        env=env2,
                        output=lambda message: None,
                    )
            self.assertIn(
                "existing installation architecture mismatch",
                str(raised.exception),
            )
            probe.assert_not_called()
            self.assertFalse(_lock_path(env2).exists())
            self.assertEqual(_snapshot_tree(target), snapshot)

    def test_update_refusals_preserve_existing_lock(self) -> None:
        def assert_lock_preserved(
            env: dict[str, str],
            failure_callable,
        ) -> str:
            lock = _lock_path(env)
            lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock.write_bytes(b"pre-existing lock sentinel\n")
            os.chmod(lock, 0o600)
            before = _lock_snapshot(lock)
            real_acquire = installer._acquire_update_lock
            calls = {"count": 0}

            def tracking_acquire(values):
                calls["count"] += 1
                return real_acquire(values)

            with patch.object(
                installer,
                "_acquire_update_lock",
                side_effect=tracking_acquire,
            ):
                with self.assertRaises(installer.InstallError) as raised:
                    failure_callable(env)
            self.assertEqual(calls["count"], 0)
            self.assertTrue(lock.is_file())
            self.assertEqual(_lock_snapshot(lock), before)
            return str(raised.exception)

        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-lock-python-"
        ) as kdir:
            kit = _make_kit(Path(kdir), arch=NATIVE_ARCH, schema=2)
            with _runtime_patches():
                target = installer.install_kit(
                    kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            snapshot = _snapshot_tree(target)
            foreign_python = _synthetic_python(
                base / "synthetic-foreign-python", OTHER_ARCH
            )
            probe = _unexpected_probe()

            def fail_python(env_values):
                with _runtime_patches(probe=probe):
                    installer.update_kit(
                        kit,
                        env=env_values,
                        python=str(foreign_python),
                        output=lambda message: None,
                    )

            message = assert_lock_preserved(env, fail_python)
            self.assertIn(
                "selected Python architecture mismatch", message
            )
            probe.assert_not_called()
            self.assertEqual(_snapshot_tree(target), snapshot)

        with _isolated_env() as (base, env2), tempfile.TemporaryDirectory(
            prefix="arm56-lock-existing-"
        ) as kdir:
            external_arch = OTHER_ARCH
            arm_kit = _make_kit(
                Path(kdir) / "arm", arch=external_arch, schema=2
            )
            arm_python = _synthetic_python(
                base / "synthetic-existing-python", external_arch
            )
            with _runtime_patches(host_arch=external_arch):
                target = installer.install_kit(
                    arm_kit,
                    env=env2,
                    python=str(arm_python),
                    output=lambda message: None,
                )
            snapshot = _snapshot_tree(target)
            native_kit = _make_kit(
                Path(kdir) / "native", arch=NATIVE_ARCH, schema=2
            )
            probe = _unexpected_probe()

            def fail_existing(env_values):
                with _runtime_patches(probe=probe):
                    installer.update_kit(
                        native_kit,
                        env=env_values,
                        output=lambda message: None,
                    )

            message = assert_lock_preserved(env2, fail_existing)
            self.assertIn(
                "existing installation architecture mismatch", message
            )
            probe.assert_not_called()
            self.assertEqual(_snapshot_tree(target), snapshot)

    def test_update_rechecks_selected_python_under_lock(self) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-lock-recheck-"
        ) as kdir:
            kit = _make_kit(Path(kdir), arch=NATIVE_ARCH, schema=2)
            native_python = _synthetic_python(
                base / "synthetic-native-python", NATIVE_ARCH
            )
            with _runtime_patches():
                target = installer.install_kit(
                    kit,
                    env=env,
                    python=str(native_python),
                    output=lambda message: None,
                )
            snapshot = _snapshot_tree(target)
            real_acquire = installer._acquire_update_lock
            swapped = {"done": False}

            def acquire_after_swap(values):
                if not swapped["done"]:
                    swapped["done"] = True
                    _synthetic_python(native_python, OTHER_ARCH)
                return real_acquire(values)

            probe = _unexpected_probe()
            with _runtime_patches(probe=probe), patch.object(
                installer,
                "_acquire_update_lock",
                side_effect=acquire_after_swap,
            ):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.update_kit(
                        kit,
                        env=env,
                        output=lambda message: None,
                    )
            self.assertTrue(swapped["done"])
            self.assertIn(
                "selected Python architecture mismatch",
                str(raised.exception),
            )
            probe.assert_not_called()
            self.assertEqual(_snapshot_tree(target), snapshot)

    def _assert_symlink_update_refusal(
        self,
        *,
        env: dict[str, str],
        new_kit: Path,
        link_path: Path,
        external: Path,
        expected_label: str,
    ) -> None:
        lock_path = _lock_path(env)
        self.assertFalse(lock_path.exists())
        external_before = _snapshot_tree(external)
        link_target_before = os.readlink(link_path)
        reads: list[tuple[Path, Path, str]] = []
        real_read = installer.read_regular_file

        def tracking_read(path, label):
            read_path = Path(path)
            reads.append(
                (
                    read_path,
                    read_path.resolve(strict=False),
                    label,
                )
            )
            return real_read(path, label)

        real_acquire = installer._acquire_update_lock
        acquire_calls = {"count": 0}

        def tracking_acquire(values):
            acquire_calls["count"] += 1
            return real_acquire(values)

        probe = _unexpected_probe()
        with patch.object(
            installer, "read_regular_file", side_effect=tracking_read
        ), patch.object(
            installer,
            "_acquire_update_lock",
            side_effect=tracking_acquire,
        ), _runtime_patches(probe=probe):
            with self.assertRaises(installer.InstallError) as raised:
                installer.update_kit(
                    new_kit,
                    env=env,
                    output=lambda message: None,
                )
        message = str(raised.exception)
        self.assertIn("symbolic link", message)
        self.assertIn(expected_label, message)
        self.assertEqual(acquire_calls["count"], 0)
        self.assertFalse(lock_path.exists())
        probe.assert_not_called()
        self.assertTrue(link_path.is_symlink())
        self.assertEqual(os.readlink(link_path), link_target_before)
        target_lexical = installer.install_dir(env)
        external_resolved = external.resolve()
        for read_path, resolved, label in reads:
            self.assertFalse(
                _is_within(read_path, target_lexical),
                f"unexpected read inside existing installation: "
                f"{read_path} ({label})",
            )
            self.assertFalse(
                _is_within(resolved, external_resolved),
                f"unexpected read through symlink outside installation: "
                f"{resolved} ({label})",
            )
        self.assertEqual(_snapshot_tree(external), external_before)

    def _prepare_update_symlink_case(
        self,
        base: Path,
        kdir: Path,
        env: dict[str, str],
    ) -> tuple[Path, Path]:
        old_kit = _make_kit(
            kdir / "old", arch=NATIVE_ARCH, schema=2
        )
        with _runtime_patches():
            target = installer.install_kit(
                old_kit,
                env=env,
                python=sys.executable,
                output=lambda message: None,
            )
        new_kit = _make_kit(
            kdir / "new",
            arch=NATIVE_ARCH,
            schema=2,
            overrides={"launch.py": b"# update after symlink\n"},
        )
        return target, new_kit

    def test_update_precheck_rejects_symlink_installation_root(self) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-symlink-root-"
        ) as kdir:
            target, new_kit = self._prepare_update_symlink_case(
                base, Path(kdir), env
            )
            external = base / "external-install"
            shutil.move(str(target), str(external))
            target.symlink_to(external, target_is_directory=True)
            self._assert_symlink_update_refusal(
                env=env,
                new_kit=new_kit,
                link_path=target,
                external=external,
                expected_label="existing installation directory",
            )

    def test_update_precheck_rejects_symlink_helper_source_directory(
        self,
    ) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-symlink-source-"
        ) as kdir:
            target, new_kit = self._prepare_update_symlink_case(
                base, Path(kdir), env
            )
            source_dir = (
                target / "coinpaper_wayland" / "native"
            )
            external = base / "external-native"
            shutil.move(str(source_dir), str(external))
            source_dir.symlink_to(external, target_is_directory=True)
            self._assert_symlink_update_refusal(
                env=env,
                new_kit=new_kit,
                link_path=source_dir,
                external=external,
                expected_label=(
                    "existing installation helper source directory"
                ),
            )

    def test_update_precheck_rejects_symlink_helper_library_directory(
        self,
    ) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-symlink-helper-"
        ) as kdir:
            target, new_kit = self._prepare_update_symlink_case(
                base, Path(kdir), env
            )
            helper_dir = target / ".local" / "coinpaper-wayland"
            external = base / "external-helper-dir"
            shutil.move(str(helper_dir), str(external))
            helper_dir.symlink_to(external, target_is_directory=True)
            self._assert_symlink_update_refusal(
                env=env,
                new_kit=new_kit,
                link_path=helper_dir,
                external=external,
                expected_label=(
                    "existing installation helper library directory"
                ),
            )

    @unittest.skipUnless(
        NATIVE_ARCH == "x86_64",
        "legacy schema 1 is the released x86_64 contract",
    )
    def test_update_legacy_schema1_install_transitions_to_schema2(self) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-transition-"
        ) as kdir:
            root = Path(kdir)
            old_kit = _make_kit(
                root / "old",
                arch="x86_64",
                schema=1,
                extra_files={"legacy-marker.txt": b"legacy\n"},
            )
            with _runtime_patches():
                target = installer.install_kit(
                    old_kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
                old_metadata = _write_metadata_schema1(target)
            self.assertEqual(old_metadata["schema"], 1)
            settings = (
                Path(env["XDG_CONFIG_HOME"])
                / "coinpaper-wayland"
                / "settings.json"
            )
            settings.parent.mkdir(parents=True)
            settings.write_bytes(b'{"version":1,"language":"ru"}\n')
            foreign = target / "foreign.txt"
            foreign.write_bytes(b"keep\n")
            new_launch = (
                (old_kit / "launch.py").read_bytes()
                + b"# schema2-update\n"
            )
            new_kit = _make_kit(
                root / "new",
                arch="x86_64",
                schema=2,
                overrides={"launch.py": new_launch},
            )
            launcher = installer.launcher_path(env)
            launcher_target = os.readlink(launcher)
            with _runtime_patches() as probe:
                installer.update_kit(
                    new_kit,
                    env=env,
                    output=lambda message: None,
                )
            manifest = delivery.load_manifest(target / "manifest.json")
            metadata = _read_json(target / "install.json")
            self.assertEqual(manifest["schema"], 2)
            self.assertEqual(manifest["arch"], "x86_64")
            self.assertEqual(metadata["schema"], 2)
            self.assertEqual(metadata["arch"], "x86_64")
            self.assertEqual(metadata["python"], old_metadata["python"])
            self.assertEqual(
                (target / "launch.py").read_bytes(), new_launch
            )
            self.assertFalse((target / "legacy-marker.txt").exists())
            self.assertEqual(foreign.read_bytes(), b"keep\n")
            self.assertEqual(
                settings.read_bytes(), b'{"version":1,"language":"ru"}\n'
            )
            self.assertEqual(os.readlink(launcher), launcher_target)
            self.assertEqual(probe.call_count, 1)

    @unittest.skipUnless(
        NATIVE_ARCH == "x86_64",
        "legacy schema 1 is the released x86_64 contract",
    )
    def test_update_legacy_install_with_schema1_kit_writes_schema2_metadata(
        self,
    ) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm56-transition-s1-"
        ) as kdir:
            root = Path(kdir)
            old_kit = _make_kit(
                root / "old", arch="x86_64", schema=1
            )
            new_launch = b"# schema1 kit update\n"
            new_kit = _make_kit(
                root / "new",
                arch="x86_64",
                schema=1,
                overrides={"launch.py": new_launch},
            )
            with _runtime_patches():
                target = installer.install_kit(
                    old_kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
                _write_metadata_schema1(target)
            with _runtime_patches():
                installer.update_kit(
                    new_kit,
                    env=env,
                    output=lambda message: None,
                )
            manifest = delivery.load_manifest(target / "manifest.json")
            metadata = _read_json(target / "install.json")
            self.assertEqual(manifest["schema"], 1)
            self.assertNotIn("arch", manifest)
            self.assertEqual(metadata["schema"], 2)
            self.assertEqual(metadata["arch"], "x86_64")
            self.assertEqual(
                (target / "launch.py").read_bytes(), new_launch
            )

    def test_update_rejects_contradictory_metadata_and_helper_elf(
        self,
    ) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm56-contradictions-"
        ) as kdir:
            root = Path(kdir)
            kit = _make_kit(root / "kit", arch=NATIVE_ARCH, schema=2)
            new_kit = _make_kit(
                root / "new",
                arch=NATIVE_ARCH,
                schema=2,
                overrides={"launch.py": b"# new\n"},
            )
            with _runtime_patches():
                target = installer.install_kit(
                    kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            metadata_path = target / "install.json"
            metadata = _read_json(metadata_path)
            metadata["arch"] = OTHER_ARCH
            metadata_path.write_text(
                json.dumps(metadata, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            os.chmod(metadata_path, 0o644)
            snapshot = _snapshot_tree(target)
            probe = _unexpected_probe()
            with _runtime_patches(probe=probe):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.update_kit(
                        new_kit,
                        env=env,
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn(
                "existing installation metadata architecture mismatch",
                message,
            )
            self.assertIn(OTHER_ARCH, message)
            self.assertIn(NATIVE_ARCH, message)
            probe.assert_not_called()
            self.assertEqual(_snapshot_tree(target), snapshot)

            with _runtime_patches(probe=probe):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.uninstall_kit(
                        env=env, output=lambda message: None
                    )
            self.assertIn(
                "existing installation metadata architecture mismatch",
                str(raised.exception),
            )
            self.assertEqual(_snapshot_tree(target), snapshot)
            probe.assert_not_called()

            # Restore coherent metadata, then corrupt installed helper ELF
            # and update manifest hashes to make it a metadata/ELF conflict.
            metadata["arch"] = NATIVE_ARCH
            metadata_path.write_text(
                json.dumps(metadata, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            os.chmod(metadata_path, 0o644)
            _rewrite_existing_helper_arch(
                target, SYNTHETIC_ELF_BY_ARCH[OTHER_ARCH]
            )
            snapshot = _snapshot_tree(target)
            probe = _unexpected_probe()
            with _runtime_patches(probe=probe):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.update_kit(
                        new_kit,
                        env=env,
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn(
                "existing installation helper architecture mismatch",
                message,
            )
            self.assertIn(NATIVE_ARCH, message)
            self.assertIn(OTHER_ARCH, message)
            probe.assert_not_called()
            self.assertEqual(_snapshot_tree(target), snapshot)

    def test_update_rollback_preserves_old_installation(self) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm56-rollback-"
        ) as kdir:
            root = Path(kdir)
            old_kit = _make_kit(root / "old", arch=NATIVE_ARCH, schema=2)
            new_kit = _make_kit(
                root / "new",
                arch=NATIVE_ARCH,
                schema=2,
                overrides={"launch.py": b"# updated launch\n"},
            )
            with _runtime_patches():
                target = installer.install_kit(
                    old_kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            snapshot = _snapshot_tree(target)
            launcher = installer.launcher_path(env)
            launcher_target = os.readlink(launcher)
            real_write = installer._write_file_atomic
            calls = {"count": 0}
            failed = {"done": False}

            def failing_write(path: Path, data: bytes, mode: int) -> None:
                calls["count"] += 1
                if not failed["done"] and calls["count"] >= 2:
                    failed["done"] = True
                    raise OSError("simulated update write failure")
                real_write(path, data, mode)

            with _runtime_patches() as probe, patch.object(
                installer,
                "_write_file_atomic",
                side_effect=failing_write,
            ):
                with self.assertRaises(
                    (OSError, installer.InstallError)
                ) as raised:
                    installer.update_kit(
                        new_kit,
                        env=env,
                        output=lambda message: None,
                    )
            self.assertIn(
                "simulated update write failure", str(raised.exception)
            )
            self.assertGreaterEqual(calls["count"], 2)
            self.assertEqual(_snapshot_tree(target), snapshot)
            self.assertEqual(os.readlink(launcher), launcher_target)
            self.assertEqual(probe.call_count, 1)

    def test_install_rollback_after_launcher_failure(self) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm56-install-rollback-"
        ) as kdir:
            kit = _make_kit(Path(kdir), arch=NATIVE_ARCH, schema=2)
            with _runtime_patches(), patch.object(
                installer.os,
                "symlink",
                side_effect=OSError("simulated launcher link failure"),
            ):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.install_kit(
                        kit,
                        env=env,
                        python=sys.executable,
                        output=lambda message: None,
                    )
            self.assertIn(
                "simulated launcher link failure",
                str(raised.exception),
            )
            _assert_clean_install_area(self, env)

    def test_uninstall_schema2_and_legacy_schema1_without_helper_load(
        self,
    ) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-uninstall-schema2-"
        ) as kdir:
            kit = _make_kit(Path(kdir), arch=NATIVE_ARCH, schema=2)
            with _runtime_patches():
                target = installer.install_kit(
                    kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            settings = (
                Path(env["XDG_CONFIG_HOME"])
                / "coinpaper-wayland"
                / "settings.json"
            )
            settings.parent.mkdir(parents=True)
            settings.write_bytes(b'{"version":1}\n')
            probe = _unexpected_probe()
            with patch.object(installer, "_probe_python", probe):
                installer.uninstall_kit(
                    env=env, output=lambda message: None
                )
            probe.assert_not_called()
            self.assertFalse(target.exists())
            self.assertFalse(installer.launcher_path(env).exists())
            self.assertEqual(settings.read_bytes(), b'{"version":1}\n')

        if NATIVE_ARCH != "x86_64":
            return
        with _isolated_env() as (_base, env2), tempfile.TemporaryDirectory(
            prefix="arm56-uninstall-schema1-"
        ) as kdir:
            kit = _make_kit(Path(kdir), arch="x86_64", schema=1)
            with _runtime_patches():
                target = installer.install_kit(
                    kit,
                    env=env2,
                    python=sys.executable,
                    output=lambda message: None,
                )
            _write_metadata_schema1(target)
            probe = _unexpected_probe()
            with patch.object(installer, "_probe_python", probe):
                installer.uninstall_kit(
                    env=env2, output=lambda message: None
                )
            probe.assert_not_called()
            self.assertFalse(target.exists())
            self.assertFalse(installer.launcher_path(env2).exists())

    def test_install_py_standalone_precheck_schema1_and_schema2(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "arm56_install_script",
            PROJECT_ROOT / "install.py",
        )
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        with tempfile.TemporaryDirectory(
            prefix="arm56-precheck-"
        ) as temporary:
            root = Path(temporary)
            valid = {
                "schema1-x86": _make_kit(
                    root / "s1", arch="x86_64", schema=1
                ),
                "schema2-x86": _make_kit(
                    root / "s2x", arch="x86_64", schema=2
                ),
                "schema2-arm": _make_kit(
                    root / "s2a", arch="aarch64", schema=2
                ),
            }
            real_import = builtins.__import__

            def guarded_import(name, *args, **kwargs):
                if name == "coinpaper_wayland" or name.startswith(
                    "coinpaper_wayland."
                ):
                    raise AssertionError(
                        "precheck must not import the kit package"
                    )
                return real_import(name, *args, **kwargs)

            with patch(
                "builtins.__import__", side_effect=guarded_import
            ):
                for label, kit in valid.items():
                    with self.subTest(valid=label):
                        module._precheck_kit(kit)

            manifest_path = valid["schema2-x86"] / "manifest.json"
            original_manifest = _read_json(manifest_path)
            for label, mutate in (
                (
                    "unknown-arch",
                    lambda m: m.__setitem__("arch", "arm64"),
                ),
                (
                    "missing-arch",
                    lambda m: m.pop("arch", None),
                ),
            ):
                with self.subTest(manifest_case=label):
                    kit = _make_kit(
                        root / label, arch="x86_64", schema=2
                    )
                    manifest = _read_json(kit / "manifest.json")
                    mutate(manifest)
                    (kit / "manifest.json").write_text(
                        json.dumps(
                            manifest,
                            ensure_ascii=False,
                            indent=2,
                            sort_keys=True,
                        )
                        + "\n",
                        encoding="utf-8",
                    )
                    os.chmod(kit / "manifest.json", 0o644)
                    with self.assertRaises(module._PrecheckError):
                        module._precheck_kit(kit)

            with self.subTest("schema1-with-arch"):
                kit = _make_kit(
                    root / "s1arch", arch="x86_64", schema=1
                )
                manifest = _read_json(kit / "manifest.json")
                manifest["arch"] = "x86_64"
                (kit / "manifest.json").write_text(
                    json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8",
                )
                os.chmod(kit / "manifest.json", 0o644)
                with self.assertRaises(module._PrecheckError):
                    module._precheck_kit(kit)

            with self.subTest("helper-mismatch"):
                kit = _make_kit(
                    root / "mismatch",
                    arch="x86_64",
                    schema=2,
                    helper_bytes=SYNTHETIC_AARCH64_ELF,
                )
                with self.assertRaisesRegex(
                    module._PrecheckError, "architecture mismatch"
                ):
                    module._precheck_kit(kit)

            with self.subTest("corrupt-helper"):
                kit = _make_kit(
                    root / "corrupt",
                    arch="x86_64",
                    schema=2,
                    helper_bytes=b"\x7fELF",
                )
                with self.assertRaisesRegex(
                    module._PrecheckError, "invalid Layer Shell helper"
                ):
                    module._precheck_kit(kit)

            with self.subTest("missing-helper"):
                kit = _make_kit(
                    root / "missing", arch="x86_64", schema=2
                )
                helper = kit / _expected_helper_rel(kit)
                helper.unlink()
                helper.parent.rmdir()
                helper.parent.parent.rmdir()
                delivery.write_manifest(
                    kit,
                    delivery.build_manifest(kit, schema=2, arch="x86_64"),
                )
                with self.assertRaisesRegex(
                    module._PrecheckError, "missing the Layer Shell helper"
                ):
                    module._precheck_kit(kit)

            with self.subTest("extra-helper"):
                kit = _make_kit(
                    root / "extra", arch="x86_64", schema=2
                )
                extra = kit / HELPER_DIR_REL / "libextra.so"
                extra.write_bytes(SYNTHETIC_X86_64_ELF)
                delivery.write_manifest(
                    kit,
                    delivery.build_manifest(kit, schema=2, arch="x86_64"),
                )
                with self.assertRaisesRegex(
                    module._PrecheckError, "exactly one"
                ):
                    module._precheck_kit(kit)

            with self.subTest("tampered-checksum"):
                kit = _make_kit(
                    root / "tamper", arch="x86_64", schema=2
                )
                license_path = kit / "LICENSE"
                license_path.write_bytes(
                    license_path.read_bytes() + b"tampered\n"
                )
                with self.assertRaisesRegex(
                    module._PrecheckError, "integrity mismatch"
                ):
                    module._precheck_kit(kit)
            self.assertTrue(original_manifest["schema"] == 2)

    def test_install_py_standalone_precheck_schema3(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "arm583_install_script",
            PROJECT_ROOT / "install.py",
        )
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        with tempfile.TemporaryDirectory(
            prefix="arm583-precheck3-"
        ) as temporary:
            root = Path(temporary)
            valid = _make_universal_kit(root / "valid")

            corrupt_checksum = _make_universal_kit(
                root / "corrupt-checksum"
            )
            other_rel = _universal_helper_rel(
                corrupt_checksum, OTHER_ARCH
            )
            (corrupt_checksum / other_rel).write_bytes(b"\x7fELF")

            corrupt_header = _make_universal_kit(
                root / "corrupt-header"
            )
            other_rel = _universal_helper_rel(
                corrupt_header, OTHER_ARCH
            )
            (corrupt_header / other_rel).write_bytes(b"\x7fELF")
            delivery.write_manifest(
                corrupt_header,
                delivery.build_manifest(corrupt_header, schema=3),
            )

            swapped = _make_universal_kit(root / "swapped")
            x86_rel = _universal_helper_rel(swapped, "x86_64")
            arm_rel = _universal_helper_rel(swapped, "aarch64")
            x86_bytes = (swapped / x86_rel).read_bytes()
            arm_bytes = (swapped / arm_rel).read_bytes()
            (swapped / x86_rel).write_bytes(arm_bytes)
            (swapped / arm_rel).write_bytes(x86_bytes)
            delivery.write_manifest(
                swapped,
                delivery.build_manifest(swapped, schema=3),
            )

            missing = _make_universal_kit(root / "missing")
            (missing / _universal_helper_rel(missing, OTHER_ARCH)).unlink()

            def append_manifest_file(
                kit: Path, relative: str, data: bytes
            ) -> None:
                target = kit / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                os.chmod(target, 0o644)
                manifest = delivery.load_manifest(kit / "manifest.json")
                manifest["files"].append(
                    {
                        "path": relative,
                        "mode": "100644",
                        "size": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }
                )
                delivery.write_manifest(kit, manifest)

            extra_so = _make_universal_kit(root / "extra-so")
            append_manifest_file(
                extra_so, "extra.so", SYNTHETIC_X86_64_ELF
            )
            renamed_elf = _make_universal_kit(root / "renamed-elf")
            append_manifest_file(
                renamed_elf,
                "coinpaper_wayland/renamed.bin",
                SYNTHETIC_AARCH64_ELF,
            )
            bad_arch = _make_universal_kit(root / "bad-arch")
            manifest = _read_json(bad_arch / "manifest.json")
            manifest["architectures"].pop("aarch64")
            delivery.write_manifest(bad_arch, manifest)
            top_arch = _make_universal_kit(root / "top-arch")
            manifest = _read_json(top_arch / "manifest.json")
            manifest["arch"] = "x86_64"
            delivery.write_manifest(top_arch, manifest)

            real_import = builtins.__import__

            def guarded_import(name, *args, **kwargs):
                if name == "coinpaper_wayland" or name.startswith(
                    "coinpaper_wayland."
                ):
                    raise AssertionError(
                        "precheck must not import the kit package"
                    )
                return real_import(name, *args, **kwargs)

            cases = (
                (valid, None),
                (
                    corrupt_checksum,
                    "integrity mismatch",
                ),
                (
                    corrupt_header,
                    "invalid Layer Shell helper",
                ),
                (swapped, "architecture mismatch"),
                (missing, "missing files"),
                (extra_so, "allows only"),
                (renamed_elf, "unexpected ELF"),
                (bad_arch, "architectures"),
                (top_arch, "structure"),
            )
            with patch(
                "builtins.__import__", side_effect=guarded_import
            ):
                for kit, fragment in cases:
                    with self.subTest(kit=kit.name):
                        if fragment is None:
                            module._precheck_kit(kit)
                        else:
                            with self.assertRaisesRegex(
                                module._PrecheckError, fragment
                            ):
                                module._precheck_kit(kit)

    def test_universal_install_selects_host_helper_and_uninstall(
        self,
    ) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm583-universal-install-"
        ) as kdir:
            kit = _make_universal_kit(Path(kdir))
            selected_rel = _universal_helper_rel(kit, NATIVE_ARCH)
            with _runtime_patches() as probe:
                target = installer.install_kit(
                    kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(
                Path(probe.call_args.args[2]), kit / selected_rel
            )
            manifest, metadata = _assert_universal_installed(
                self, target, NATIVE_ARCH
            )
            self.assertNotIn(
                "architectures", manifest
            )
            self.assertEqual(metadata["arch"], NATIVE_ARCH)
            settings = (
                Path(env["XDG_CONFIG_HOME"])
                / "coinpaper-wayland"
                / "settings.json"
            )
            settings.parent.mkdir(parents=True)
            settings.write_bytes(b'{"version":1,"language":"en"}\n')
            foreign = target / "foreign.txt"
            foreign.write_bytes(b"keep universal\n")
            with _runtime_patches():
                installer.uninstall_kit(
                    env=env, output=lambda message: None
                )
            self.assertFalse(installer.launcher_path(env).exists())
            self.assertFalse((target / _installed_helper_rel()).exists())
            self.assertFalse((target / HELPER_DIR_REL).exists())
            self.assertEqual(foreign.read_bytes(), b"keep universal\n")
            self.assertEqual(
                settings.read_bytes(),
                b'{"version":1,"language":"en"}\n',
            )

    def test_universal_install_rejects_damaged_missing_or_swapped_helpers(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(
            prefix="arm583-universal-reject-kits-"
        ) as root_dir:
            root = Path(root_dir)
            cases = (
                ("corrupted-unused", "checksum"),
                ("corrupted-header", "header"),
                ("swapped", "swap"),
                ("missing-unused", "missing"),
            )
            for label, mode in cases:
                with self.subTest(case=label), _isolated_env() as (
                    _base,
                    env,
                ), tempfile.TemporaryDirectory(
                    prefix="arm583-universal-reject-"
                ) as kdir:
                    kit = _make_universal_kit(Path(kdir))
                    other_rel = _universal_helper_rel(kit, OTHER_ARCH)
                    x86_rel = _universal_helper_rel(kit, "x86_64")
                    arm_rel = _universal_helper_rel(kit, "aarch64")
                    if mode == "checksum":
                        (kit / other_rel).write_bytes(b"\x7fELF")
                        fragment = "integrity mismatch"
                    elif mode == "header":
                        (kit / other_rel).write_bytes(b"\x7fELF")
                        delivery.write_manifest(
                            kit,
                            delivery.build_manifest(kit, schema=3),
                        )
                        fragment = (
                            f"invalid {OTHER_ARCH} Layer Shell helper"
                        )
                    elif mode == "swap":
                        x86_bytes = (kit / x86_rel).read_bytes()
                        arm_bytes = (kit / arm_rel).read_bytes()
                        (kit / x86_rel).write_bytes(arm_bytes)
                        (kit / arm_rel).write_bytes(x86_bytes)
                        delivery.write_manifest(
                            kit,
                            delivery.build_manifest(kit, schema=3),
                        )
                        fragment = "architecture mismatch"
                    else:
                        (kit / other_rel).unlink()
                        fragment = "missing files"
                    probe = _unexpected_probe()
                    with _runtime_patches(probe=probe):
                        with self.assertRaises(
                            (
                                delivery.DeliveryError,
                                installer.InstallError,
                            )
                        ) as raised:
                            installer.install_kit(
                                kit,
                                env=env,
                                python=sys.executable,
                                output=lambda message: None,
                            )
                    self.assertIn(
                        fragment, str(raised.exception)
                    )
                    probe.assert_not_called()
                    _assert_clean_install_area(self, env)

    def test_universal_install_rollback_after_launcher_failure(
        self,
    ) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm583-universal-install-rollback-"
        ) as kdir:
            kit = _make_universal_kit(Path(kdir))
            with _runtime_patches(), patch.object(
                installer.os,
                "symlink",
                side_effect=OSError(
                    "simulated universal launcher link failure"
                ),
            ):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.install_kit(
                        kit,
                        env=env,
                        python=sys.executable,
                        output=lambda message: None,
                    )
            self.assertIn(
                "simulated universal launcher link failure",
                str(raised.exception),
            )
            _assert_clean_install_area(self, env)
            self.assertFalse(
                (installer.install_dir(env) / HELPER_DIR_REL).exists()
            )

    def test_universal_update_schema2_repeated_and_rollback(
        self,
    ) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm583-universal-update-"
        ) as kdir:
            root = Path(kdir)
            old_kit = _make_kit(
                root / "old", arch=NATIVE_ARCH, schema=2
            )
            with _runtime_patches():
                target = installer.install_kit(
                    old_kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            settings = (
                Path(env["XDG_CONFIG_HOME"])
                / "coinpaper-wayland"
                / "settings.json"
            )
            settings.parent.mkdir(parents=True)
            settings.write_bytes(b'{"version":1,"language":"ru"}\n')
            foreign = target / "foreign.txt"
            foreign.write_bytes(b"keep across updates\n")
            launcher = installer.launcher_path(env)
            launcher_target = os.readlink(launcher)

            for version in ("v1", "v2"):
                update_kit = _make_universal_kit(
                    root / f"universal-{version}",
                    overrides={
                        "launch.py": (
                            f"# universal {version}\n".encode("utf-8")
                        )
                    },
                )
                selected_rel = _universal_helper_rel(
                    update_kit, NATIVE_ARCH
                )
                with _runtime_patches() as probe:
                    installer.update_kit(
                        update_kit,
                        env=env,
                        python=sys.executable,
                        output=lambda message: None,
                    )
                self.assertEqual(probe.call_count, 1)
                self.assertEqual(
                    Path(probe.call_args.args[2]),
                    update_kit / selected_rel,
                )
                manifest, metadata = _assert_universal_installed(
                    self, target, NATIVE_ARCH
                )
                self.assertEqual(
                    (target / "launch.py").read_bytes(),
                    f"# universal {version}\n".encode("utf-8"),
                )
                self.assertEqual(
                    metadata["manifest_sha256"],
                    hashlib.sha256(
                        (target / "manifest.json").read_bytes()
                    ).hexdigest(),
                )
                self.assertEqual(
                    settings.read_bytes(),
                    b'{"version":1,"language":"ru"}\n',
                )
                self.assertEqual(
                    foreign.read_bytes(),
                    b"keep across updates\n",
                )
                self.assertEqual(
                    os.readlink(launcher), launcher_target
                )

            before_rollback = _snapshot_tree(target)
            rollback_kit = _make_universal_kit(
                root / "universal-v3",
                overrides={"launch.py": b"# universal v3\n"},
            )
            real_write = installer._write_file_atomic
            calls = {"count": 0}
            failed = {"done": False}

            def failing_write(
                path: Path, data: bytes, mode: int
            ) -> None:
                calls["count"] += 1
                if not failed["done"] and calls["count"] >= 2:
                    failed["done"] = True
                    raise OSError(
                        "simulated universal rollback failure"
                    )
                real_write(path, data, mode)

            with _runtime_patches() as probe, patch.object(
                installer,
                "_write_file_atomic",
                side_effect=failing_write,
            ):
                with self.assertRaises(
                    (OSError, installer.InstallError)
                ) as raised:
                    installer.update_kit(
                        rollback_kit,
                        env=env,
                        output=lambda message: None,
                    )
            self.assertIn(
                "simulated universal rollback failure",
                str(raised.exception),
            )
            self.assertGreaterEqual(calls["count"], 2)
            self.assertEqual(_snapshot_tree(target), before_rollback)
            _assert_universal_installed(self, target, NATIVE_ARCH)
            self.assertEqual(
                (target / "launch.py").read_bytes(),
                b"# universal v2\n",
            )
            self.assertEqual(probe.call_count, 1)

    @unittest.skipUnless(
        NATIVE_ARCH == "x86_64",
        "legacy schema 1 installation is the released x86_64 contract",
    )
    def test_universal_update_from_schema1_installation(self) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm583-universal-schema1-"
        ) as kdir:
            root = Path(kdir)
            old_kit = _make_kit(
                root / "old", arch="x86_64", schema=1
            )
            with _runtime_patches():
                target = installer.install_kit(
                    old_kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
                _write_metadata_schema1(target)
            settings = (
                Path(env["XDG_CONFIG_HOME"])
                / "coinpaper-wayland"
                / "settings.json"
            )
            settings.parent.mkdir(parents=True)
            settings.write_bytes(b'{"version":1}\n')
            foreign = target / "foreign.txt"
            foreign.write_bytes(b"legacy foreign\n")
            update_kit = _make_universal_kit(
                root / "universal",
                overrides={"launch.py": b"# universal from schema1\n"},
            )
            with _runtime_patches() as probe:
                installer.update_kit(
                    update_kit,
                    env=env,
                    output=lambda message: None,
                )
            self.assertEqual(probe.call_count, 1)
            manifest, metadata = _assert_universal_installed(
                self, target, "x86_64"
            )
            self.assertEqual(manifest["arch"], "x86_64")
            self.assertEqual(metadata["arch"], "x86_64")
            self.assertEqual(
                (target / "launch.py").read_bytes(),
                b"# universal from schema1\n",
            )
            self.assertEqual(
                settings.read_bytes(), b'{"version":1}\n'
            )
            self.assertEqual(
                foreign.read_bytes(), b"legacy foreign\n"
            )


class SimulatedArmArchitectureTests(unittest.TestCase):
    """ARM host/Python/kit modeling with synthetic ELF; no ARM execution."""

    def _aarch64_install(
        self,
        base: Path,
        env: dict[str, str],
        *,
        kit: Path | None = None,
    ) -> tuple[Path, Path, MagicMock]:
        if kit is None:
            kit = _make_kit(
                base / "arm-kit", arch="aarch64", schema=2
            )
        python = _synthetic_python(
            base / "synthetic-aarch64-python", "aarch64"
        )
        with _runtime_patches(host_arch="aarch64") as probe:
            target = installer.install_kit(
                kit,
                env=env,
                python=str(python),
                output=lambda message: None,
            )
        return target, python, probe

    def test_simulated_aarch64_install_and_update_write_schema2_arch(
        self,
    ) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-arm-kits-"
        ) as kdir:
            root = Path(kdir)
            old_kit = _make_kit(
                root / "arm-old", arch="aarch64", schema=2
            )
            target, python, probe = self._aarch64_install(
                base, env, kit=old_kit
            )
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(python.read_bytes(), SYNTHETIC_AARCH64_ELF)
            manifest = delivery.load_manifest(target / "manifest.json")
            self.assertEqual(manifest["schema"], 2)
            self.assertEqual(manifest["arch"], "aarch64")
            metadata = _read_json(target / "install.json")
            self.assertEqual(metadata["schema"], 2)
            self.assertEqual(metadata["arch"], "aarch64")
            self.assertEqual(metadata["python"], str(python))

            new_launch = b"# simulated arm update\n"
            new_kit = _make_kit(
                root / "arm-new",
                arch="aarch64",
                schema=2,
                overrides={"launch.py": new_launch},
            )
            with _runtime_patches(host_arch="aarch64") as update_probe:
                installer.update_kit(
                    new_kit,
                    env=env,
                    python=str(python),
                    output=lambda message: None,
                )
            self.assertEqual(update_probe.call_count, 1)
            self.assertEqual(python.read_bytes(), SYNTHETIC_AARCH64_ELF)
            self.assertEqual(
                (target / "launch.py").read_bytes(), new_launch
            )
            metadata = _read_json(target / "install.json")
            self.assertEqual(metadata["schema"], 2)
            self.assertEqual(metadata["arch"], "aarch64")

    def test_simulated_aarch64_host_rejects_x86_64_kit_before_side_effects(
        self,
    ) -> None:
        with _isolated_env() as (_base, env), tempfile.TemporaryDirectory(
            prefix="arm56-arm-host-mismatch-"
        ) as kdir:
            kit = _make_kit(
                Path(kdir), arch="x86_64", schema=2
            )
            probe = _unexpected_probe()
            with _runtime_patches(
                host_arch="aarch64", probe=probe
            ):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.install_kit(
                        kit,
                        env=env,
                        python=sys.executable,
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn("host architecture mismatch", message)
            self.assertIn("x86_64", message)
            self.assertIn("aarch64", message)
            probe.assert_not_called()
            _assert_clean_install_area(self, env)

    def test_simulated_aarch64_rejects_x86_64_python_before_probe(
        self,
    ) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-arm-python-mismatch-"
        ) as kdir:
            kit = _make_kit(
                Path(kdir), arch="aarch64", schema=2
            )
            x86_python = _synthetic_python(
                base / "synthetic-x86_64-python", "x86_64"
            )
            probe = _unexpected_probe()
            with _runtime_patches(
                host_arch="aarch64", probe=probe
            ):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.install_kit(
                        kit,
                        env=env,
                        python=str(x86_python),
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn("selected Python architecture mismatch", message)
            self.assertIn("aarch64", message)
            self.assertIn("x86_64", message)
            probe.assert_not_called()
            self.assertEqual(x86_python.read_bytes(), SYNTHETIC_X86_64_ELF)
            _assert_clean_install_area(self, env)

    def test_existing_aarch64_install_rejected_by_native_x86_64_update(
        self,
    ) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-existing-arm-"
        ) as kdir:
            target, _python, _probe = self._aarch64_install(base, env)
            snapshot = _snapshot_tree(target)
            native_kit = _make_kit(
                Path(kdir) / "native", arch=NATIVE_ARCH, schema=2
            )
            probe = _unexpected_probe()
            with _runtime_patches(probe=probe):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.update_kit(
                        native_kit,
                        env=env,
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn(
                "existing installation architecture mismatch", message
            )
            self.assertIn("aarch64", message)
            self.assertIn(NATIVE_ARCH, message)
            probe.assert_not_called()
            self.assertEqual(_snapshot_tree(target), snapshot)

    @unittest.skipUnless(
        NATIVE_ARCH == "x86_64",
        "requires a native x86_64 installation to update with modeled ARM",
    )
    def test_existing_x86_64_install_rejected_by_simulated_aarch64_update(
        self,
    ) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm56-existing-x86-"
        ) as kdir:
            native_kit = _make_kit(
                Path(kdir) / "native", arch="x86_64", schema=2
            )
            with _runtime_patches():
                target = installer.install_kit(
                    native_kit,
                    env=env,
                    python=sys.executable,
                    output=lambda message: None,
                )
            snapshot = _snapshot_tree(target)
            aarch_kit = _make_kit(
                Path(kdir) / "arm", arch="aarch64", schema=2
            )
            aarch_python = _synthetic_python(
                base / "synthetic-aarch64-python", "aarch64"
            )
            probe = _unexpected_probe()
            with _runtime_patches(
                host_arch="aarch64", probe=probe
            ):
                with self.assertRaises(installer.InstallError) as raised:
                    installer.update_kit(
                        aarch_kit,
                        env=env,
                        python=str(aarch_python),
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn(
                "existing installation architecture mismatch", message
            )
            self.assertIn("x86_64", message)
            self.assertIn("aarch64", message)
            probe.assert_not_called()
            self.assertEqual(_snapshot_tree(target), snapshot)

    def test_simulated_aarch64_universal_install_and_python_checks(
        self,
    ) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm583-arm-universal-install-"
        ) as kdir:
            root = Path(kdir)
            arm_python = _synthetic_python(
                base / "synthetic-arm-python", "aarch64"
            )
            x86_python = _synthetic_python(
                base / "synthetic-x86-python", "x86_64"
            )
            python_kit = _make_universal_kit(root / "python-kit")
            probe = _unexpected_probe()
            with _runtime_patches(
                host_arch="aarch64", probe=probe
            ):
                with self.assertRaises(
                    installer.InstallError
                ) as raised:
                    installer.install_kit(
                        python_kit,
                        env=env,
                        python=str(x86_python),
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn(
                "selected Python architecture mismatch", message
            )
            self.assertIn("aarch64", message)
            self.assertIn("x86_64", message)
            probe.assert_not_called()
            _assert_clean_install_area(self, env)

            corrupt_kit = _make_universal_kit(root / "corrupt-kit")
            x86_rel = _universal_helper_rel(
                corrupt_kit, "x86_64"
            )
            (corrupt_kit / x86_rel).write_bytes(b"\x7fELF")
            delivery.write_manifest(
                corrupt_kit,
                delivery.build_manifest(corrupt_kit, schema=3),
            )
            probe = _unexpected_probe()
            with _runtime_patches(
                host_arch="aarch64", probe=probe
            ):
                with self.assertRaises(
                    (delivery.DeliveryError, installer.InstallError)
                ) as raised:
                    installer.install_kit(
                        corrupt_kit,
                        env=env,
                        python=str(arm_python),
                        output=lambda message: None,
                    )
            self.assertIn(
                "invalid x86_64 Layer Shell helper",
                str(raised.exception),
            )
            probe.assert_not_called()
            _assert_clean_install_area(self, env)

            kit = _make_universal_kit(root / "install-kit")
            arm_rel = _universal_helper_rel(kit, "aarch64")
            with _runtime_patches(
                host_arch="aarch64"
            ) as probe:
                target = installer.install_kit(
                    kit,
                    env=env,
                    python=str(arm_python),
                    output=lambda message: None,
                )
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(
                Path(probe.call_args.args[2]), kit / arm_rel
            )
            _assert_universal_installed(self, target, "aarch64")

    def test_simulated_aarch64_universal_update_schema2(self) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm583-arm-universal-update-"
        ) as kdir:
            root = Path(kdir)
            arm_python = _synthetic_python(
                base / "synthetic-arm-python", "aarch64"
            )
            old_kit = _make_kit(
                root / "old-arm", arch="aarch64", schema=2
            )
            with _runtime_patches(host_arch="aarch64"):
                target = installer.install_kit(
                    old_kit,
                    env=env,
                    python=str(arm_python),
                    output=lambda message: None,
                )
            settings = (
                Path(env["XDG_CONFIG_HOME"])
                / "coinpaper-wayland"
                / "settings.json"
            )
            settings.parent.mkdir(parents=True)
            settings.write_bytes(b'{"version":1}\n')
            foreign = target / "foreign.txt"
            foreign.write_bytes(b"keep arm foreign\n")
            update_kit = _make_universal_kit(
                root / "universal-arm",
                overrides={
                    "launch.py": b"# simulated arm universal\n"
                },
            )
            arm_rel = _universal_helper_rel(
                update_kit, "aarch64"
            )
            with _runtime_patches(
                host_arch="aarch64"
            ) as probe:
                installer.update_kit(
                    update_kit,
                    env=env,
                    python=str(arm_python),
                    output=lambda message: None,
                )
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(
                Path(probe.call_args.args[2]),
                update_kit / arm_rel,
            )
            _assert_universal_installed(
                self, target, "aarch64"
            )
            self.assertEqual(
                (target / "launch.py").read_bytes(),
                b"# simulated arm universal\n",
            )
            self.assertEqual(
                settings.read_bytes(), b'{"version":1}\n'
            )
            self.assertEqual(
                foreign.read_bytes(), b"keep arm foreign\n"
            )

    def test_universal_update_rejects_existing_other_arch_installation(
        self,
    ) -> None:
        with _isolated_env() as (base, env), tempfile.TemporaryDirectory(
            prefix="arm583-universal-other-arch-"
        ) as kdir:
            root = Path(kdir)
            other_python = _synthetic_python(
                base / "synthetic-other-python", OTHER_ARCH
            )
            other_kit = _make_kit(
                root / "other-kit",
                arch=OTHER_ARCH,
                schema=2,
            )
            with _runtime_patches(host_arch=OTHER_ARCH):
                target = installer.install_kit(
                    other_kit,
                    env=env,
                    python=str(other_python),
                    output=lambda message: None,
                )
            snapshot = _snapshot_tree(target)
            universal = _make_universal_kit(
                root / "universal-kit"
            )
            probe = _unexpected_probe()
            with _runtime_patches(probe=probe):
                with self.assertRaises(
                    installer.InstallError
                ) as raised:
                    installer.update_kit(
                        universal,
                        env=env,
                        output=lambda message: None,
                    )
            message = str(raised.exception)
            self.assertIn(
                "existing installation architecture mismatch",
                message,
            )
            self.assertIn(OTHER_ARCH, message)
            self.assertIn(NATIVE_ARCH, message)
            probe.assert_not_called()
            self.assertEqual(_snapshot_tree(target), snapshot)


if __name__ == "__main__":
    unittest.main()
