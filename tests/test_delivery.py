"""Delivery manifest schema 1/2/3 and helper-architecture tests.

All schema/arch/helper/composition checks in ``AutonomousDeliveryTests`` use
only TemporaryDirectory fixtures assembled from tracked repository files.
EXPLICITLY SYNTHETIC ELF64 headers (x86_64 and aarch64) are used for the
helper; they are only byte strings and are never loaded or executed.
Schema 3 tests model a universal kit with both architecture helpers and
derive/verify the installed schema 2 manifest for one selected architecture.

``ReleasedArchiveIntegrationTests`` is a separate integration check for the
released 0.1.0 ZIP. It verifies the published SHA-256 before extraction,
checks the archive root and every relative path after stripping that root,
extracts only inside a TemporaryDirectory and is skipped only when the archive
path is absent (including a patched path in-process).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from coinpaper_wayland import core, delivery, helper_arch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RELEASED_ARCHIVE = (
    PROJECT_ROOT
    / "dist"
    / "stable-0.1.0"
    / "coinpaper-wayland-install-0.1.0.zip"
)
RELEASED_ARCHIVE_SHA256 = (
    "86fb79547464caf1e417d45d18c8090a65083c9b7ffd9c63d48b2b5174ecf9e0"
)
ARCHIVE_ROOT_NAME = f"{delivery.KIT_NAME}-{delivery.KIT_VERSION}"
HELPER_SOURCE_REL = "coinpaper_wayland/native/layershell_helper.cpp"
HELPER_DIR_REL = ".local/coinpaper-wayland"
HELPER_PREFIX = "liblayershell_helper_"

# Tracked repository files used to assemble autonomous kit fixtures.
TRACKED_KIT_FILES = {
    "install.py": "install.py",
    "install.sh": "install.sh",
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
    HELPER_SOURCE_REL: HELPER_SOURCE_REL,
}


def _synthetic_elf_header(
    machine: int,
    *,
    magic: bytes = b"\x7fELF",
) -> bytes:
    """Return an EXPLICITLY SYNTHETIC ELF64 LE ET_DYN header (never loaded)."""
    ident = bytearray(16)
    ident[:4] = magic
    ident[4] = 2  # ELFCLASS64
    ident[5] = 1  # ELFDATA2LSB
    ident[6] = 1  # EV_CURRENT
    ident[7] = 0
    header = struct.pack(
        "<16sHHIQQQIHHHHHH",
        bytes(ident),
        3,  # ET_DYN
        machine,
        1,  # EV_CURRENT
        0, 0, 0, 0, 64, 0, 0, 0, 0, 0,
    )
    assert len(header) == 64
    return header


# EXPLICITLY SYNTHETIC fixtures; only header bytes, never executed/loaded.
SYNTHETIC_X86_64_ELF = _synthetic_elf_header(62)
SYNTHETIC_AARCH64_ELF = _synthetic_elf_header(183)


def _expected_helper_rel(kit: Path) -> str:
    source = (kit / HELPER_SOURCE_REL).read_bytes()
    digest = hashlib.sha256(source).hexdigest()[:16]
    return f"{HELPER_DIR_REL}/{HELPER_PREFIX}{digest}.so"


def _expected_universal_helper_rel(kit: Path, arch: str) -> str:
    source = (kit / HELPER_SOURCE_REL).read_bytes()
    digest = hashlib.sha256(source).hexdigest()[:16]
    return f"{HELPER_DIR_REL}/{arch}/{HELPER_PREFIX}{digest}.so"


def _copy_tracked_files(kit: Path) -> None:
    for relative, source_relative in TRACKED_KIT_FILES.items():
        source = PROJECT_ROOT / source_relative
        if not source.is_file():
            raise AssertionError(
                f"tracked fixture file missing: {source_relative}"
            )
        target = kit / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    kit.mkdir(exist_ok=True)


def _make_autonomous_kit(directory: Path, helper_bytes: bytes) -> Path:
    kit = directory / "kit"
    kit.mkdir()
    _copy_tracked_files(kit)
    helper = kit / _expected_helper_rel(kit)
    helper.parent.mkdir(parents=True, exist_ok=True)
    helper.write_bytes(helper_bytes)
    return kit


def _make_universal_kit(
    directory: Path,
    *,
    x86_helper: bytes = SYNTHETIC_X86_64_ELF,
    aarch64_helper: bytes = SYNTHETIC_AARCH64_ELF,
) -> Path:
    kit = directory / "kit"
    kit.mkdir()
    _copy_tracked_files(kit)
    for arch, data in (
        ("x86_64", x86_helper),
        ("aarch64", aarch64_helper),
    ):
        helper = kit / _expected_universal_helper_rel(kit, arch)
        helper.parent.mkdir(parents=True, exist_ok=True)
        helper.write_bytes(data)
    return kit


def _add_manifest_file(
    kit: Path,
    manifest: dict,
    relative: str,
    data: bytes,
) -> dict:
    target = kit / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    os.chmod(target, 0o644)
    updated = json.loads(json.dumps(manifest))
    updated["files"].append(
        {
            "path": relative,
            "mode": "100644",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    )
    return updated


def _write_manifest(kit: Path, *, schema: int = 1, arch: str | None = None) -> dict:
    manifest = delivery.build_manifest(kit, schema=schema, arch=arch)
    delivery.write_manifest(kit, manifest)
    return manifest


def _verify_kit_autonomous(kit: Path) -> dict:
    # Core export files are not needed for manifest/helper delivery checks.
    with patch.object(core, "verify_exported_runtime"):
        return delivery.verify_kit(kit)


def _archive_member_parts(
    name: str,
    *,
    root_name: str = ARCHIVE_ROOT_NAME,
) -> tuple[str, ...] | None:
    """Validate a ZIP member name; return safe relative parts (None for dir)."""
    if not name or "\0" in name or "\\" in name or name.startswith("/"):
        raise AssertionError(f"unsafe archive path: {name!r}")
    parts = name.split("/")
    if not parts[0] or parts[0] in (".", ".."):
        raise AssertionError(f"unsafe archive root component: {name!r}")
    prefix = f"{root_name}/"
    if name == f"{root_name}/":
        return None
    if not name.startswith(prefix):
        raise AssertionError(
            f"archive entry outside root {root_name!r}: {name!r}"
        )
    relative = name[len(prefix):]
    if not relative:
        raise AssertionError(f"empty relative archive path: {name!r}")
    is_directory = relative.endswith("/")
    if is_directory:
        relative = relative[:-1]
    raw_parts = relative.split("/")
    if not raw_parts or any(part in ("", ".", "..") for part in raw_parts):
        raise AssertionError(
            f"unsafe relative archive path after root: {name!r}"
        )
    normalized = PurePosixPath(*raw_parts)
    if normalized.is_absolute() or normalized.parts != tuple(raw_parts):
        raise AssertionError(
            f"unsafe normalized archive path: {name!r}"
        )
    return None if is_directory else tuple(raw_parts)


def _safe_extract_released_archive(
    archive_path: Path,
    destination: Path,
) -> Path:
    archive_path = Path(archive_path)
    destination = Path(destination)
    if destination.is_symlink() or not destination.is_dir():
        raise AssertionError(
            f"extraction destination must be a real directory: {destination}"
        )
    destination_resolved = destination.resolve()
    with zipfile.ZipFile(archive_path) as bundle:
        infos = bundle.infolist()
        roots: set[str] = set()
        for info in infos:
            name = info.filename
            if not name or "\0" in name or "\\" in name or name.startswith("/"):
                raise AssertionError(f"unsafe archive path: {name!r}")
            first = name.split("/", 1)[0]
            if not first or first in (".", ".."):
                raise AssertionError(f"unsafe archive root: {name!r}")
            roots.add(first)
            if stat.S_ISLNK((info.external_attr >> 16) & 0xFFFF):
                raise AssertionError(f"symlink not allowed in archive: {name!r}")
            _archive_member_parts(name)
        if roots != {ARCHIVE_ROOT_NAME}:
            raise AssertionError(
                f"unexpected archive root(s): {sorted(roots)}; "
                f"expected {ARCHIVE_ROOT_NAME}"
            )
        kit_root = destination_resolved / ARCHIVE_ROOT_NAME
        entries: list[tuple[zipfile.ZipInfo, tuple[str, ...]]] = []
        for info in infos:
            parts = _archive_member_parts(info.filename)
            if parts is None:
                continue
            target = kit_root.joinpath(*parts)
            try:
                target.resolve(strict=False).relative_to(destination_resolved)
            except ValueError as error:
                raise AssertionError(
                    f"archive path escapes temporary directory: "
                    f"{info.filename!r}"
                ) from error
            entries.append((info, parts))
        kit_root.mkdir(parents=True, exist_ok=True)
        for info, parts in entries:
            target = kit_root.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bundle.read(info))
            mode = (info.external_attr >> 16) & 0o777
            os.chmod(target, 0o755 if mode & 0o111 else 0o644)
    if not kit_root.is_dir() or kit_root.is_symlink():
        raise AssertionError(
            f"archive root directory missing after extraction: {kit_root}"
        )
    return kit_root


class AutonomousDeliveryTests(unittest.TestCase):
    """Autonomous schema/arch/composition/ELF tests without dist archive."""

    def _kit(self, helper_bytes: bytes = SYNTHETIC_X86_64_ELF) -> Path:
        temporary = tempfile.TemporaryDirectory(
            prefix="arm55-autonomous-delivery-"
        )
        self.addCleanup(temporary.cleanup)
        return _make_autonomous_kit(Path(temporary.name), helper_bytes)

    def _universal_kit(
        self,
        *,
        x86_helper: bytes = SYNTHETIC_X86_64_ELF,
        aarch64_helper: bytes = SYNTHETIC_AARCH64_ELF,
    ) -> Path:
        temporary = tempfile.TemporaryDirectory(
            prefix="arm58-universal-delivery-"
        )
        self.addCleanup(temporary.cleanup)
        return _make_universal_kit(
            Path(temporary.name),
            x86_helper=x86_helper,
            aarch64_helper=aarch64_helper,
        )

    def test_schema3_build_verify_and_installed_manifest(self) -> None:
        kit = self._universal_kit()
        manifest = delivery.build_manifest(kit, schema=3)
        self.assertEqual(manifest["schema"], 3)
        self.assertNotIn("arch", manifest)
        x86_rel = _expected_universal_helper_rel(kit, "x86_64")
        arm_rel = _expected_universal_helper_rel(kit, "aarch64")
        self.assertEqual(
            manifest["architectures"],
            {
                "x86_64": {"helper": x86_rel},
                "aarch64": {"helper": arm_rel},
            },
        )
        manifest_paths = {e["path"] for e in manifest["files"]}
        self.assertIn(x86_rel, manifest_paths)
        self.assertIn(arm_rel, manifest_paths)
        delivery.write_manifest(kit, schema=3)
        written = json.loads(
            (kit / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(written["schema"], 3)
        self.assertEqual(
            delivery.validate_manifest(written)["architectures"],
            manifest["architectures"],
        )
        with patch.object(
            helper_arch,
            "host_arch",
            side_effect=AssertionError("must not compare host architecture"),
        ), patch.object(
            helper_arch,
            "read_helper_arch",
            side_effect=AssertionError("must use safe read_regular_file"),
        ):
            verified = _verify_kit_autonomous(kit)
        self.assertEqual(verified["schema"], 3)
        self.assertEqual(
            helper_arch.elf_arch((kit / x86_rel).read_bytes()),
            "x86_64",
        )
        self.assertEqual(
            helper_arch.elf_arch((kit / arm_rel).read_bytes()),
            "aarch64",
        )

        source = (kit / HELPER_SOURCE_REL).read_bytes()
        digest = hashlib.sha256(source).hexdigest()[:16]
        installed_helper = f"{HELPER_DIR_REL}/{HELPER_PREFIX}{digest}.so"
        for selected_arch, selected_rel, other_rel in (
            ("x86_64", x86_rel, arm_rel),
            ("aarch64", arm_rel, x86_rel),
        ):
            with self.subTest(installed_arch=selected_arch):
                installed = delivery.build_installed_manifest(
                    verified, selected_arch
                )
                self.assertEqual(installed["schema"], 2)
                self.assertEqual(installed["arch"], selected_arch)
                self.assertNotIn("architectures", installed)
                installed_paths = {
                    e["path"] for e in installed["files"]
                }
                self.assertIn(installed_helper, installed_paths)
                self.assertNotIn(selected_rel, installed_paths)
                self.assertNotIn(other_rel, installed_paths)
                self.assertEqual(
                    len(installed["files"]),
                    len(verified["files"]) - 1,
                )
                self.assertEqual(
                    delivery.validate_manifest(installed),
                    installed,
                )
                # Staging only the selected helper under the canonical
                # installed path must verify as a schema 2 installed kit.
                with tempfile.TemporaryDirectory(
                    prefix="arm58-installed-tree-"
                ) as installed_tmp:
                    tree = Path(installed_tmp) / "installed"
                    tree.mkdir()
                    for entry in installed["files"]:
                        source_rel = (
                            selected_rel
                            if entry["path"] == installed_helper
                            else entry["path"]
                        )
                        target = tree / entry["path"]
                        target.parent.mkdir(
                            parents=True, exist_ok=True
                        )
                        target.write_bytes(
                            (kit / source_rel).read_bytes()
                        )
                        os.chmod(
                            target,
                            0o755
                            if entry["mode"] == "100755"
                            else 0o644,
                        )
                    delivery.write_manifest(tree, installed)
                    with patch.object(
                        helper_arch,
                        "host_arch",
                        side_effect=AssertionError(
                            "must not compare host architecture"
                        ),
                    ), patch.object(
                        helper_arch,
                        "read_helper_arch",
                        side_effect=AssertionError(
                            "must use safe read_regular_file"
                        ),
                    ):
                        installed_verified = (
                            _verify_kit_autonomous(tree)
                        )
                    self.assertEqual(
                        installed_verified["schema"], 2
                    )
                    self.assertEqual(
                        installed_verified["arch"], selected_arch
                    )
                    self.assertEqual(
                        helper_arch.elf_arch(
                            (tree / installed_helper).read_bytes()
                        ),
                        selected_arch,
                    )

    def test_schema3_corruption_of_either_library_is_rejected(self) -> None:
        for target_arch in ("x86_64", "aarch64"):
            # Checksum/size mismatch is rejected even without updating manifest.
            kit = self._universal_kit()
            helper_rel = _expected_universal_helper_rel(kit, target_arch)
            _write_manifest(kit, schema=3)
            (kit / helper_rel).write_bytes(b"\x7fELF")
            with self.subTest(case="checksum", target=target_arch):
                with self.assertRaisesRegex(
                    delivery.DeliveryError, "integrity mismatch"
                ) as raised:
                    _verify_kit_autonomous(kit)
                self.assertIn(target_arch, str(raised.exception))

            # Corrupted ELF header with an updated manifest.
            kit = self._universal_kit()
            helper_rel = _expected_universal_helper_rel(kit, target_arch)
            (kit / helper_rel).write_bytes(b"\x7fELF")
            _write_manifest(kit, schema=3)
            with self.subTest(case="header", target=target_arch):
                with self.assertRaisesRegex(
                    delivery.DeliveryError,
                    f"invalid {target_arch} Layer Shell helper ELF header",
                ):
                    _verify_kit_autonomous(kit)

            # Swapped architecture bytes with updated manifest.
            kit = self._universal_kit()
            helper_rel = _expected_universal_helper_rel(kit, target_arch)
            wrong_header = (
                SYNTHETIC_AARCH64_ELF
                if target_arch == "x86_64"
                else SYNTHETIC_X86_64_ELF
            )
            (kit / helper_rel).write_bytes(wrong_header)
            _write_manifest(kit, schema=3)
            with self.subTest(case="mismatch", target=target_arch):
                with self.assertRaisesRegex(
                    delivery.DeliveryError, "architecture mismatch"
                ) as raised:
                    _verify_kit_autonomous(kit)
                message = str(raised.exception)
                self.assertIn(helper_rel, message)
                self.assertIn(target_arch, message)

    def test_schema3_missing_extra_symlink_and_composition_checks(self) -> None:
        # Missing helper library on disk.
        kit = self._universal_kit()
        arm_rel = _expected_universal_helper_rel(kit, "aarch64")
        _write_manifest(kit, schema=3)
        (kit / arm_rel).unlink()
        with self.subTest(case="missing-helper-file"):
            with self.assertRaisesRegex(
                delivery.DeliveryError, "missing files"
            ) as raised:
                _verify_kit_autonomous(kit)
            self.assertIn(arm_rel, str(raised.exception))

        # Missing common file and extra unlisted file.
        kit = self._universal_kit()
        _write_manifest(kit, schema=3)
        (kit / "LICENSE").unlink()
        with self.subTest(case="missing-common"):
            with self.assertRaisesRegex(
                delivery.DeliveryError, "missing files"
            ):
                _verify_kit_autonomous(kit)
        kit = self._universal_kit()
        _write_manifest(kit, schema=3)
        (kit / "unexpected.txt").write_bytes(b"extra\n")
        with self.subTest(case="extra-common"):
            with self.assertRaisesRegex(
                delivery.DeliveryError, "unexpected files"
            ):
                _verify_kit_autonomous(kit)

        # Missing one helper entry, extra helper library, symlink helper.
        kit = self._universal_kit()
        manifest = _write_manifest(kit, schema=3)
        missing_entry = json.loads(json.dumps(manifest))
        missing_entry["files"] = [
            entry
            for entry in missing_entry["files"]
            if entry["path"] != arm_rel
        ]
        with self.subTest(case="missing-helper-entry"):
            with self.assertRaisesRegex(
                delivery.DeliveryError, "missing helper entries"
            ):
                delivery.validate_manifest(missing_entry)

        kit = self._universal_kit()
        extra_helper = (
            kit
            / HELPER_DIR_REL
            / "x86_64"
            / "liblayershell_helper_1111111111111111.so"
        )
        extra_helper.write_bytes(SYNTHETIC_X86_64_ELF)
        with self.subTest(case="extra-helper-manifest"):
            with self.assertRaises(delivery.DeliveryError):
                delivery.build_manifest(kit, schema=3)

        kit = self._universal_kit()
        _write_manifest(kit, schema=3)
        arm_rel = _expected_universal_helper_rel(kit, "aarch64")
        x86_rel = _expected_universal_helper_rel(kit, "x86_64")
        (kit / arm_rel).unlink()
        (kit / arm_rel).symlink_to(kit / x86_rel)
        with self.subTest(case="symlink-helper"):
            with self.assertRaisesRegex(
                delivery.DeliveryError, "symbolic link not allowed"
            ) as raised:
                _verify_kit_autonomous(kit)
            self.assertIn(arm_rel, str(raised.exception))

        # Tampered checksum on common file.
        kit = self._universal_kit()
        _write_manifest(kit, schema=3)
        license_path = kit / "LICENSE"
        license_path.write_bytes(
            license_path.read_bytes() + b"tampered\n"
        )
        with self.subTest(case="common-checksum"):
            with self.assertRaisesRegex(
                delivery.DeliveryError, "integrity mismatch"
            ):
                _verify_kit_autonomous(kit)

    def test_schema3_manifest_structure_and_canonical_paths(self) -> None:
        kit = self._universal_kit()
        manifest = delivery.build_manifest(kit, schema=3)
        arm_rel = _expected_universal_helper_rel(kit, "aarch64")
        x86_rel = _expected_universal_helper_rel(kit, "x86_64")

        missing_architectures = json.loads(json.dumps(manifest))
        missing_architectures.pop("architectures")
        top_level_arch = json.loads(json.dumps(manifest))
        top_level_arch["arch"] = "x86_64"
        missing_arm = json.loads(json.dumps(manifest))
        missing_arm["architectures"].pop("aarch64")
        extra_arch = json.loads(json.dumps(manifest))
        extra_arch["architectures"]["riscv64"] = {"helper": arm_rel}
        for label, bad in (
            ("missing-architectures", missing_architectures),
            ("top-level-arch", top_level_arch),
            ("missing-arch-key", missing_arm),
            ("extra-arch-key", extra_arch),
        ):
            with self.subTest(case=label):
                with self.assertRaises(delivery.DeliveryError):
                    delivery.validate_manifest(bad)

        for label, bad_path in (
            (
                "legacy-canonical-path",
                f"{HELPER_DIR_REL}/{HELPER_PREFIX}{'a' * 16}.so",
            ),
            ("wrong-arch-dir", arm_rel.replace("/aarch64/", "/x86_64/")),
            (
                "nested-path",
                f"{HELPER_DIR_REL}/aarch64/nested/{PurePosixPath(arm_rel).name}",
            ),
            (
                "bad-basename",
                f"{HELPER_DIR_REL}/aarch64/liblayershell_helper_nothex.so",
            ),
        ):
            bad = json.loads(json.dumps(manifest))
            bad["architectures"]["aarch64"]["helper"] = bad_path
            for entry in bad["files"]:
                if entry["path"] == arm_rel:
                    entry["path"] = bad_path
            with self.subTest(case=label):
                with self.assertRaises(delivery.DeliveryError):
                    delivery.validate_manifest(bad)

        # Canonical path shape is valid, but filename digest is not the
        # source digest: verify_kit must reject it.
        wrong_digest_name = (
            f"{HELPER_DIR_REL}/aarch64/"
            f"{HELPER_PREFIX}0000000000000000.so"
        )
        kit = self._universal_kit()
        manifest = delivery.build_manifest(kit, schema=3)
        arm_rel = _expected_universal_helper_rel(kit, "aarch64")
        renamed = kit / wrong_digest_name
        (kit / arm_rel).rename(renamed)
        manifest["architectures"]["aarch64"]["helper"] = (
            wrong_digest_name
        )
        for entry in manifest["files"]:
            if entry["path"] == arm_rel:
                entry["path"] = wrong_digest_name
                break
        delivery.write_manifest(kit, manifest)
        with self.subTest(case="wrong-digest-name"):
            with self.assertRaisesRegex(
                delivery.DeliveryError, "does not match its source digest"
            ):
                _verify_kit_autonomous(kit)

        # Stray legacy helper in the universal manifest is rejected.
        legacy = json.loads(json.dumps(manifest))
        legacy["files"].append(
            {
                "path": f"{HELPER_DIR_REL}/{HELPER_PREFIX}{'b' * 16}.so",
                "mode": "100644",
                "size": 64,
                "sha256": hashlib.sha256(
                    SYNTHETIC_X86_64_ELF
                ).hexdigest(),
            }
        )
        with self.subTest(case="legacy-extra-helper"):
            with self.assertRaises(delivery.DeliveryError):
                delivery.validate_manifest(legacy)

        self.assertEqual(x86_rel, manifest["architectures"]["x86_64"]["helper"])

    def test_build_installed_manifest_schema1_schema2_and_selection(self) -> None:
        # Schema 2 installed manifest is preserved for matching arch.
        kit2 = self._kit(SYNTHETIC_X86_64_ELF)
        manifest2 = delivery.build_manifest(
            kit2, schema=2, arch="x86_64"
        )
        installed2 = delivery.build_installed_manifest(
            manifest2, "x86_64"
        )
        self.assertEqual(installed2["schema"], 2)
        self.assertEqual(installed2["arch"], "x86_64")
        self.assertEqual(installed2["files"], manifest2["files"])
        self.assertEqual(
            delivery.build_installed_manifest(manifest2)["arch"],
            "x86_64",
        )
        with self.assertRaisesRegex(
            delivery.DeliveryError, "architecture mismatch"
        ):
            delivery.build_installed_manifest(manifest2, "aarch64")

        # Schema 1 is converted to installed schema 2 legacy x86_64.
        kit1 = self._kit(SYNTHETIC_X86_64_ELF)
        manifest1 = delivery.build_manifest(kit1)
        installed1 = delivery.build_installed_manifest(
            manifest1, "x86_64"
        )
        self.assertEqual(installed1["schema"], 2)
        self.assertEqual(installed1["arch"], "x86_64")
        self.assertEqual(installed1["files"], manifest1["files"])
        self.assertEqual(
            delivery.build_installed_manifest(manifest1)["arch"],
            "x86_64",
        )
        with self.assertRaises(delivery.DeliveryError):
            delivery.build_installed_manifest(manifest1, "aarch64")

        # Schema 3 requires explicit arch and rejects noncanonical/unknown arch.
        kit3 = self._universal_kit()
        manifest3 = delivery.build_manifest(kit3, schema=3)
        with self.assertRaisesRegex(
            delivery.DeliveryError, "explicit installation arch"
        ):
            delivery.build_installed_manifest(manifest3)
        for bad_arch in ("amd64", "arm64", "riscv64", ""):
            with self.subTest(bad_arch=bad_arch):
                with self.assertRaises(delivery.DeliveryError):
                    delivery.build_installed_manifest(
                        manifest3, bad_arch
                    )

    def test_schema3_rejects_extra_libraries_with_recomputed_manifests(
        self,
    ) -> None:
        base_kit = self._universal_kit()
        helper_basename = PurePosixPath(
            _expected_universal_helper_rel(base_kit, "x86_64")
        ).name
        cases = (
            (
                "package-x86-helper-copy",
                f"coinpaper_wayland/{helper_basename}",
                SYNTHETIC_X86_64_ELF,
                True,
            ),
            (
                "root-extra-so",
                "extra.so",
                SYNTHETIC_AARCH64_ELF,
                True,
            ),
            (
                "aarch64-extra-bin-elf",
                f"{HELPER_DIR_REL}/aarch64/extra.bin",
                SYNTHETIC_X86_64_ELF,
                True,
            ),
            (
                "x86-extra-bin-nonelf",
                f"{HELPER_DIR_REL}/x86_64/extra.bin",
                b"not-elf-extra\n",
                True,
            ),
            (
                "renamed-common-x86-elf",
                "coinpaper_wayland/renamed_x86.bin",
                SYNTHETIC_X86_64_ELF,
                False,
            ),
            (
                "renamed-common-arm-elf",
                "coinpaper_wayland/renamed_arm.bin",
                SYNTHETIC_AARCH64_ELF,
                False,
            ),
        )
        for label, relative, data, path_structure_reject in cases:
            with self.subTest(case=label):
                kit = self._universal_kit()
                manifest = delivery.build_manifest(kit, schema=3)
                delivery.write_manifest(kit, manifest)
                updated = _add_manifest_file(
                    kit, manifest, relative, data
                )
                delivery.write_manifest(kit, updated)
                if path_structure_reject:
                    with self.assertRaises(delivery.DeliveryError):
                        delivery.validate_manifest(updated)
                    for selected_arch in ("x86_64", "aarch64"):
                        with self.subTest(
                            validate_install_arch=selected_arch
                        ):
                            with self.assertRaises(
                                delivery.DeliveryError
                            ):
                                delivery.build_installed_manifest(
                                    updated, selected_arch
                                )
                else:
                    # Content-based ELF detection happens during kit
                    # verification/build, not from manifest metadata alone.
                    delivery.validate_manifest(updated)
                with self.assertRaisesRegex(
                    delivery.DeliveryError,
                    "allows only|unexpected ELF",
                ) as raised:
                    _verify_kit_autonomous(kit)
                self.assertIn(relative, str(raised.exception))
                with self.assertRaises(delivery.DeliveryError):
                    delivery.build_manifest(kit, schema=3)

        # The original unmodified universal kit remains valid.
        original = self._universal_kit()
        _write_manifest(original, schema=3)
        self.assertEqual(
            _verify_kit_autonomous(original)["schema"], 3
        )

    def test_schema3_strict_rules_preserve_schema1_and_schema2(self) -> None:
        for schema, arch in ((2, "x86_64"), (1, None)):
            with self.subTest(schema=schema):
                kit = self._kit(SYNTHETIC_X86_64_ELF)
                extra = kit / "coinpaper_wayland" / "notes.bin"
                extra.parent.mkdir(parents=True, exist_ok=True)
                extra.write_bytes(b"ordinary common fixture\n")
                os.chmod(extra, 0o644)
                manifest = _write_manifest(
                    kit, schema=schema, arch=arch
                )
                self.assertEqual(
                    _verify_kit_autonomous(kit)["schema"], schema
                )
                installed = delivery.build_installed_manifest(
                    manifest, "x86_64"
                )
                self.assertEqual(installed["schema"], 2)
                self.assertIn(
                    "coinpaper_wayland/notes.bin",
                    {entry["path"] for entry in installed["files"]},
                )

    def test_schema1_autonomous_build_read_and_verify(self) -> None:
        kit = self._kit(SYNTHETIC_X86_64_ELF)
        manifest = delivery.build_manifest(kit)
        self.assertEqual(manifest["schema"], 1)
        self.assertNotIn("arch", manifest)
        delivery.write_manifest(kit, manifest)
        written = json.loads(
            (kit / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(written["schema"], 1)
        self.assertNotIn("arch", written)
        loaded = delivery.load_manifest(kit / "manifest.json")
        self.assertEqual(loaded, manifest)
        self.assertEqual(
            delivery.validate_manifest(written)["schema"], 1
        )
        with patch.object(
            helper_arch,
            "host_arch",
            side_effect=AssertionError("must not compare host architecture"),
        ), patch.object(
            helper_arch,
            "read_helper_arch",
            side_effect=AssertionError("must use safe read_regular_file"),
        ):
            verified = _verify_kit_autonomous(kit)
        self.assertEqual(verified["schema"], 1)
        self.assertNotIn("arch", verified)
        self.assertEqual(
            helper_arch.elf_arch((kit / _expected_helper_rel(kit)).read_bytes()),
            "x86_64",
        )

    def test_schema2_explicit_creation_for_x86_64_and_aarch64(self) -> None:
        cases = (
            ("x86_64", SYNTHETIC_X86_64_ELF),
            ("aarch64", SYNTHETIC_AARCH64_ELF),
        )
        for arch, header in cases:
            with self.subTest(arch=arch):
                kit = self._kit(header)
                manifest = delivery.build_manifest(
                    kit, schema=2, arch=arch
                )
                self.assertEqual(manifest["schema"], 2)
                self.assertEqual(manifest["arch"], arch)
                delivery.write_manifest(kit, schema=2, arch=arch)
                written = json.loads(
                    (kit / "manifest.json").read_text(encoding="utf-8")
                )
                self.assertEqual(written["schema"], 2)
                self.assertEqual(written["arch"], arch)
                self.assertEqual(
                    delivery.validate_manifest(written)["arch"], arch
                )
                with patch.object(
                    helper_arch,
                    "host_arch",
                    side_effect=AssertionError(
                        "must not compare host architecture"
                    ),
                ), patch.object(
                    helper_arch,
                    "read_helper_arch",
                    side_effect=AssertionError(
                        "must use safe read_regular_file"
                    ),
                ):
                    verified = _verify_kit_autonomous(kit)
                self.assertEqual(verified["schema"], 2)
                self.assertEqual(verified["arch"], arch)
                delivery.write_manifest(kit, manifest)
                self.assertEqual(
                    json.loads(
                        (kit / "manifest.json").read_text(encoding="utf-8")
                    ),
                    manifest,
                )

    def test_schema2_mismatch_is_rejected_in_both_directions(self) -> None:
        cases = (
            ("x86_64", "aarch64", SYNTHETIC_X86_64_ELF),
            ("aarch64", "x86_64", SYNTHETIC_AARCH64_ELF),
        )
        for actual, declared, header in cases:
            with self.subTest(actual=actual, declared=declared):
                kit = self._kit(header)
                _write_manifest(kit, schema=2, arch=declared)
                with self.assertRaises(delivery.DeliveryError) as raised:
                    _verify_kit_autonomous(kit)
                message = str(raised.exception)
                self.assertIn("architecture mismatch", message)
                self.assertIn(actual, message)
                self.assertIn(declared, message)

    def test_arm_helper_cannot_masquerade_as_legacy_schema1(self) -> None:
        kit = self._kit(SYNTHETIC_AARCH64_ELF)
        _write_manifest(kit, schema=1)
        loaded = delivery.load_manifest(kit / "manifest.json")
        self.assertEqual(loaded["schema"], 1)
        self.assertNotIn("arch", loaded)
        with self.assertRaises(delivery.DeliveryError) as raised:
            _verify_kit_autonomous(kit)
        message = str(raised.exception)
        self.assertIn("architecture mismatch", message)
        self.assertIn("legacy schema 1", message)
        self.assertIn("aarch64", message)
        self.assertIn("x86_64", message)

        legacy_with_arch = json.loads(json.dumps(loaded))
        legacy_with_arch["arch"] = "x86_64"
        with self.assertRaises(delivery.DeliveryError):
            delivery.validate_manifest(legacy_with_arch)

    def test_unknown_missing_or_noncanonical_arch_is_rejected(self) -> None:
        for value in (
            "amd64",
            "x86-64",
            "arm64",
            "ARM64",
            "riscv64",
            "",
            None,
            183,
            ["aarch64"],
        ):
            with self.subTest(arch=value):
                kit = self._kit()
                with self.assertRaises(delivery.DeliveryError):
                    delivery.build_manifest(kit, schema=2, arch=value)
        kit = self._kit()
        with self.assertRaises(delivery.DeliveryError):
            delivery.build_manifest(kit, schema=2)
        with self.assertRaises(delivery.DeliveryError):
            delivery.build_manifest(kit, schema=1, arch="x86_64")
        with self.assertRaises(delivery.DeliveryError):
            delivery.build_manifest(kit, schema=3, arch="x86_64")

        base_manifest = delivery.build_manifest(
            self._kit(), schema=2, arch="x86_64"
        )
        for arch in ("amd64", "arm64", "riscv64", "", None, 183):
            with self.subTest(validate_arch=arch):
                manifest = json.loads(json.dumps(base_manifest))
                manifest["arch"] = arch
                with self.assertRaisesRegex(
                    delivery.DeliveryError, "manifest arch"
                ):
                    delivery.validate_manifest(manifest)
        missing = json.loads(json.dumps(base_manifest))
        del missing["arch"]
        with self.assertRaisesRegex(delivery.DeliveryError, "requires arch"):
            delivery.validate_manifest(missing)

        kit = self._kit()
        manifest = json.loads(json.dumps(base_manifest))
        manifest["arch"] = "arm64"
        delivery.write_manifest(kit, manifest)
        with self.assertRaises(delivery.DeliveryError):
            delivery.verify_kit(kit)

    def test_missing_extra_or_renamed_helper_is_rejected(self) -> None:
        # Missing expected helper with a consistent manifest (schema 2/1).
        for schema, arch in ((2, "x86_64"), (1, None)):
            with self.subTest(missing_schema=schema):
                kit = self._kit()
                helper = kit / _expected_helper_rel(kit)
                helper.unlink()
                helper.parent.rmdir()
                helper.parent.parent.rmdir()
                _write_manifest(kit, schema=schema, arch=arch)
                with self.assertRaises(delivery.DeliveryError) as raised:
                    _verify_kit_autonomous(kit)
                self.assertIn("Layer Shell helper", str(raised.exception))
                self.assertIn("missing", str(raised.exception))

        # Extra helper library in the helper directory.
        kit = self._kit()
        extra = (
            kit
            / HELPER_DIR_REL
            / "liblayershell_helper_0000000000000000.so"
        )
        extra.write_bytes(SYNTHETIC_X86_64_ELF)
        _write_manifest(kit, schema=2, arch="x86_64")
        with self.assertRaises(delivery.DeliveryError) as raised:
            _verify_kit_autonomous(kit)
        self.assertIn("exactly one", str(raised.exception))
        self.assertIn("unexpected", str(raised.exception))

        # Any additional .so, including in a nested helper dir, is rejected.
        kit = self._kit()
        extra = kit / HELPER_DIR_REL / "nested" / "libextra.so"
        extra.parent.mkdir(parents=True)
        extra.write_bytes(SYNTHETIC_X86_64_ELF)
        _write_manifest(kit, schema=2, arch="x86_64")
        with self.assertRaisesRegex(
            delivery.DeliveryError, "exactly one"
        ):
            _verify_kit_autonomous(kit)

        # Expected helper renamed away from the source-digest path.
        kit = self._kit()
        helper = kit / _expected_helper_rel(kit)
        renamed = helper.with_name(
            "liblayershell_helper_0000000000000000.so"
        )
        helper.rename(renamed)
        _write_manifest(kit, schema=2, arch="x86_64")
        with self.assertRaises(delivery.DeliveryError) as raised:
            _verify_kit_autonomous(kit)
        message = str(raised.exception)
        self.assertIn("does not match its source digest", message)
        self.assertIn("expected", message)

    def test_corrupted_helper_elf_header_is_rejected(self) -> None:
        cases = (
            ("truncated", b"\x7fELF"),
            ("bad-magic", _synthetic_elf_header(62, magic=b"NOPE")),
            ("not-elf", b"not an ELF helper fixture" * 3),
        )
        for label, data in cases:
            with self.subTest(case=label):
                kit = self._kit(data)
                _write_manifest(kit, schema=2, arch="x86_64")
                with self.assertRaises(delivery.DeliveryError) as raised:
                    _verify_kit_autonomous(kit)
                message = str(raised.exception)
                self.assertIn("invalid Layer Shell helper ELF header", message)
                self.assertIn("Layer Shell helper", message)

    def test_schema2_keeps_composition_checksum_path_and_type_checks(
        self,
    ) -> None:
        kit = self._kit()
        _write_manifest(kit, schema=2, arch="x86_64")
        license_path = kit / "LICENSE"
        license_path.write_bytes(license_path.read_bytes() + b"tampered\n")
        with self.assertRaisesRegex(
            delivery.DeliveryError, "integrity mismatch"
        ):
            _verify_kit_autonomous(kit)

        kit = self._kit()
        _write_manifest(kit, schema=2, arch="x86_64")
        (kit / "unexpected.txt").write_bytes(b"extra\n")
        with self.assertRaisesRegex(
            delivery.DeliveryError, "unexpected files"
        ):
            _verify_kit_autonomous(kit)

        kit = self._kit()
        _write_manifest(kit, schema=2, arch="x86_64")
        helper = kit / _expected_helper_rel(kit)
        target = kit / "synthetic-helper-target.so"
        target.write_bytes(helper.read_bytes())
        helper.unlink()
        helper.symlink_to(target)
        with self.assertRaisesRegex(
            delivery.DeliveryError, "symbolic link not allowed"
        ):
            _verify_kit_autonomous(kit)

        kit = self._kit()
        _write_manifest(kit, schema=2, arch="x86_64")
        os.chmod(kit / "install.sh", 0o644)
        with self.assertRaisesRegex(
            delivery.DeliveryError, "mode differs"
        ):
            _verify_kit_autonomous(kit)

    def test_archive_extractor_enforces_root_and_safe_relative_paths(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(
            prefix="arm55-archive-safety-"
        ) as temporary:
            root = Path(temporary)
            archive = root / "synthetic-bad.zip"
            cases = (
                "outside/install.py",
                f"{ARCHIVE_ROOT_NAME}/../escape.txt",
                f"/{ARCHIVE_ROOT_NAME}/install.py",
                f"{ARCHIVE_ROOT_NAME}/a/./b.txt",
                f"{ARCHIVE_ROOT_NAME}/a//b.txt",
            )
            for index, bad_name in enumerate(cases):
                with self.subTest(member=bad_name):
                    archive.write_bytes(b"")
                    with zipfile.ZipFile(archive, "w") as bundle:
                        bundle.writestr(bad_name, b"unsafe")
                    destination = root / f"extract-{index}"
                    destination.mkdir()
                    with self.assertRaises(AssertionError):
                        _safe_extract_released_archive(archive, destination)
                    self.assertEqual(list(destination.iterdir()), [])
                    self.assertFalse((root / "escape.txt").exists())
            # A safe minimal archive with the expected root extracts inside
            # the temporary destination only.
            archive.write_bytes(b"")
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr(f"{ARCHIVE_ROOT_NAME}/ok.txt", b"safe\n")
            destination = root / "extract-ok"
            destination.mkdir()
            kit_root = _safe_extract_released_archive(archive, destination)
            self.assertEqual(kit_root, (destination / ARCHIVE_ROOT_NAME).resolve())
            self.assertEqual((kit_root / "ok.txt").read_bytes(), b"safe\n")
            self.assertEqual(
                list(destination.resolve().rglob("ok.txt")),
                [kit_root / "ok.txt"],
            )


class ReleasedArchiveIntegrationTests(unittest.TestCase):
    """Separate integration check for the released 0.1.0 ZIP."""

    def test_released_010_archive_hash_root_paths_and_manifest(self) -> None:
        archive = RELEASED_ARCHIVE
        if not archive.is_file():
            self.skipTest(f"released 0.1.0 ZIP is unavailable: {archive}")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.assertEqual(digest, RELEASED_ARCHIVE_SHA256)
        with tempfile.TemporaryDirectory(
            prefix="arm55-released-archive-"
        ) as temporary:
            destination = Path(temporary)
            kit = _safe_extract_released_archive(archive, destination)
            self.assertEqual(kit, (destination / ARCHIVE_ROOT_NAME).resolve())
            manifest = delivery.verify_kit(kit)
            self.assertEqual(manifest["schema"], 1)
            self.assertNotIn("arch", manifest)
            helper = kit / _expected_helper_rel(kit)
            self.assertTrue(helper.is_file())
            self.assertEqual(
                helper_arch.elf_arch(helper.read_bytes()),
                "x86_64",
            )


if __name__ == "__main__":
    unittest.main()
