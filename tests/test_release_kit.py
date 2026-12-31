"""Isolated tests for architecture-aware install kit build/check tools.

The ELF helper fixtures in this file are EXPLICITLY SYNTHETIC ELF64 objects
with section tables sufficient for the static validator. They are never
loaded or executed. Real x86_64 helper builds are covered separately by the
existing install tests; modeled aarch64 kits here validate only packaging,
naming, manifest, ELF checks and reproducibility logic, not runtime load/ABI.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = PROJECT_ROOT / "tools"
for _path in (PROJECT_ROOT, TOOLS_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from coinpaper_wayland import helper_arch
from coinpaper_wayland.delivery import universal_helper_path, verify_kit
import kit_common
from kit_common import (
    EXPORTED_HELPER_SYMBOL,
    HELPER_SOURCE_PATH,
    REQUIRED_HELPER_NEEDED,
    REQUIRED_HELPER_VERSION,
    KitCommonError,
    archive_name,
    checksum_name,
    helper_relative_path,
    host_arch,
    kit_root_name,
    public_archive_name,
    public_checksum_name,
    public_kit_root_name,
    read_helper_file,
    validate_helper_bytes,
)

CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
BUILD_SCRIPT = TOOLS_DIR / "build-install-kit.py"
CHECK_SCRIPT = TOOLS_DIR / "check-release-kit.py"
ARCHES = ("x86_64", "aarch64")
OTHER_ARCH = "aarch64" if host_arch() == "x86_64" else "x86_64"


def _synthetic_helper_elf(
    arch: str,
    *,
    needed: tuple[str, ...] = REQUIRED_HELPER_NEEDED,
    version: str = REQUIRED_HELPER_VERSION,
    export: bool = True,
    export_defined: bool = True,
    duplicate_export: bool = False,
    export_bind: int = 1,
    export_type: int = 2,
    rpath: str | None = None,
    runpath: str | None = None,
    magic: bytes = b"\x7fELF",
) -> bytes:
    """Return an EXPLICITLY SYNTHETIC ELF64 helper fixture (never loaded)."""
    machine = {"x86_64": 62, "aarch64": 183}[arch]
    dynstr = bytearray(b"\x00")

    def add_string(value: str) -> int:
        offset = len(dynstr)
        dynstr.extend(value.encode("utf-8") + b"\x00")
        return offset

    needed_offsets = [(name, add_string(name)) for name in needed]
    rpath_offset = add_string(rpath) if rpath is not None else None
    runpath_offset = add_string(runpath) if runpath is not None else None
    version_file_offset = add_string("libQt6Core.so.6")
    version_offset = add_string(version)
    export_offset = (
        add_string(EXPORTED_HELPER_SYMBOL) if export else None
    )
    dynamic_entries: list[tuple[int, int]] = [
        (1, offset) for _name, offset in needed_offsets
    ]
    if rpath_offset is not None:
        dynamic_entries.append((15, rpath_offset))
    if runpath_offset is not None:
        dynamic_entries.append((29, runpath_offset))
    dynamic_entries.append((0, 0))
    dynamic = b"".join(
        struct.pack("<qQ", tag, value)
        for tag, value in dynamic_entries
    )
    version_payload = struct.pack(
        "<HHIII",
        1,
        1,
        version_file_offset,
        16,
        0,
    ) + struct.pack(
        "<IHHII",
        0,
        0,
        8,
        version_offset,
        0,
    )
    symbols = [b"\x00" * 24]

    def make_symbol(
        name_offset: int,
        bind: int,
        symbol_type: int,
        section_index: int,
    ) -> bytes:
        info = (bind << 4) | symbol_type
        return struct.pack(
            "<IBBHQQ",
            name_offset,
            info,
            0,
            section_index,
            0x100,
            16,
        )

    if export_offset is not None:
        symbols.append(
            make_symbol(
                export_offset,
                export_bind,
                export_type,
                1 if export_defined else 0,
            )
        )
        if duplicate_export:
            symbols.append(
                make_symbol(
                    export_offset,
                    export_bind,
                    export_type,
                    1 if export_defined else 0,
                )
            )
    dynsym = b"".join(symbols)
    shstr = bytearray(b"\x00")
    section_names: dict[str, int] = {}
    for name in (
        ".dynstr",
        ".dynsym",
        ".gnu.version_r",
        ".dynamic",
        ".shstrtab",
    ):
        section_names[name] = len(shstr)
        shstr.extend(name.encode("utf-8") + b"\x00")
    blobs = (
        (".dynstr", bytes(dynstr), 3, 1, 0, 0),
        (".dynsym", dynsym, 11, 1, 1, 24),
        (".gnu.version_r", version_payload, 0x6FFFFFFE, 1, 0, 0),
        (".dynamic", dynamic, 6, 1, 0, 16),
        (".shstrtab", bytes(shstr), 3, 0, 0, 0),
    )
    image = bytearray(64)
    offsets: list[int] = []
    for _name, blob, _sh_type, _link, _info, _entsize in blobs:
        while len(image) % 8:
            image.append(0)
        offsets.append(len(image))
        image.extend(blob)
    while len(image) % 8:
        image.append(0)
    section_header_offset = len(image)
    image.extend(b"\x00" * (64 * (len(blobs) + 1)))
    ident = (
        magic
        + bytes([2, 1, 1, 0])
        + b"\x00" * 8
    )
    struct.pack_into(
        "<16sHHIQQQIHHHHHH",
        image,
        0,
        ident,
        3,  # ET_DYN
        machine,
        1,  # EV_CURRENT
        0,  # e_entry
        0,  # e_phoff
        section_header_offset,  # e_shoff
        0,  # e_flags
        64,  # e_ehsize
        56,  # e_phentsize
        0,  # e_phnum
        64,  # e_shentsize
        len(blobs) + 1,  # e_shnum
        len(blobs),  # e_shstrndx
    )
    section_index_by_name = {
        name: index + 1
        for index, (name, *_rest) in enumerate(blobs)
    }
    for index, (name, blob, sh_type, link, info, entsize) in enumerate(
        blobs, start=1
    ):
        if name == ".dynstr":
            resolved_link = 0
        else:
            resolved_link = section_index_by_name[".dynstr"]
        struct.pack_into(
            "<IIQQQQIIQQ",
            image,
            section_header_offset + index * 64,
            section_names[name],
            sh_type,
            0,
            0,
            offsets[index - 1],
            len(blob),
            resolved_link,
            info,
            8,
            entsize,
        )
    return bytes(image)


def _write_synthetic_helper(
    path: Path,
    arch: str,
    **kwargs,
) -> Path:
    path.write_bytes(_synthetic_helper_elf(arch, **kwargs))
    os.chmod(path, 0o644)
    return path


def _run_tool(script: Path, args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(script), *args],
        cwd=PROJECT_ROOT,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=180,
    )


@contextlib.contextmanager
def _temp_dir(prefix: str):
    with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
        yield Path(temporary)


def _rewrite_zip(
    source: Path,
    destination: Path,
    *,
    root_name: str | None = None,
    mutate,
) -> None:
    """Rewrite a kit ZIP deterministically with mutated relative files."""
    with zipfile.ZipFile(source) as bundle:
        names = bundle.namelist()
        old_root = names[0].split("/", 1)[0] if names else ""
        files: dict[str, bytes] = {}
        modes: dict[str, int] = {}
        for name in names:
            if name.endswith("/"):
                continue
            relative = name[len(old_root) + 1 :]
            info = bundle.getinfo(name)
            files[relative] = bundle.read(name)
            modes[relative] = (
                (info.external_attr >> 16) & 0o777
            ) or 0o644
        files = mutate(files)
    target_root = root_name or old_root
    with zipfile.ZipFile(
        destination,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as output:
        for relative in sorted(files):
            info = zipfile.ZipInfo(
                f"{target_root}/{relative}",
                date_time=(2026, 12, 21, 0, 0, 0),
            )
            info.create_system = 3
            permission = modes.get(relative, 0o644)
            info.external_attr = (0o100000 | permission) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            output.writestr(info, files[relative])


def _write_checksum(archive: Path) -> Path:
    checksum = Path(f"{archive}.sha256")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum.write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    return checksum


class KitCommonTests(unittest.TestCase):
    def test_synthetic_helper_validation_rules(self) -> None:
        for arch in ARCHES:
            with self.subTest(arch=arch):
                data = _synthetic_helper_elf(arch)
                self.assertEqual(
                    validate_helper_bytes(
                        data, expected_arch=arch
                    ),
                    arch,
                )
        with self.assertRaisesRegex(
            KitCommonError, "architecture mismatch"
        ):
            validate_helper_bytes(
                _synthetic_helper_elf("x86_64"),
                expected_arch="aarch64",
            )
        with self.assertRaisesRegex(
            KitCommonError, "invalid .* ELF header"
        ):
            validate_helper_bytes(b"\x7fELF", expected_arch="x86_64")
        with self.assertRaisesRegex(
            KitCommonError, "missing required NEEDED"
        ):
            validate_helper_bytes(
                _synthetic_helper_elf(
                    "x86_64",
                    needed=(
                        "libLayerShellQtInterface.so.6",
                        "libQt6Core.so.6",
                    ),
                ),
                expected_arch="x86_64",
            )
        with self.assertRaisesRegex(KitCommonError, "Qt5"):
            validate_helper_bytes(
                _synthetic_helper_elf(
                    "x86_64",
                    needed=REQUIRED_HELPER_NEEDED
                    + ("libQt5Core.so.5",),
                ),
                expected_arch="x86_64",
            )
        with self.assertRaisesRegex(
            KitCommonError, REQUIRED_HELPER_VERSION
        ):
            validate_helper_bytes(
                _synthetic_helper_elf(
                    "x86_64", version="Qt_6.11"
                ),
                expected_arch="x86_64",
            )
        for kwargs in (
            {"export": False},
            {"export_defined": False},
            {"duplicate_export": True},
            {"export_bind": 0},
            {"export_type": 1},
        ):
            with self.subTest(export=kwargs):
                with self.assertRaises(KitCommonError):
                    validate_helper_bytes(
                        _synthetic_helper_elf("x86_64", **kwargs),
                        expected_arch="x86_64",
                    )
        for kwargs in (
            {"rpath": "/tmp/qt-sdk/lib"},
            {"rpath": "/home/runner/qt/lib"},
            {"rpath": "/opt/build/qt/lib"},
            {"runpath": "/tmp/wayland-prefix/lib"},
            {"runpath": "/mnt/private-qt/lib"},
        ):
            with self.subTest(rpath=kwargs):
                with self.assertRaisesRegex(
                    KitCommonError, "RPATH/RUNPATH"
                ):
                    validate_helper_bytes(
                        _synthetic_helper_elf("x86_64", **kwargs),
                        expected_arch="x86_64",
                    )
        validate_helper_bytes(
            _synthetic_helper_elf(
                "x86_64", rpath="/usr/lib/x86_64-linux-gnu"
            ),
            expected_arch="x86_64",
        )
        validate_helper_bytes(
            _synthetic_helper_elf(
                "x86_64", runpath="$ORIGIN/../lib"
            ),
            expected_arch="x86_64",
        )

    def test_read_helper_rejects_symlinks(self) -> None:
        with _temp_dir("arm57-symlink-helper-") as temporary:
            target = _write_synthetic_helper(
                temporary / "real-helper.so", "x86_64"
            )
            link = temporary / "helper-link.so"
            link.symlink_to(target)
            with self.assertRaisesRegex(
                KitCommonError, "symbolic link"
            ):
                read_helper_file(
                    link,
                    expected_arch="x86_64",
                    label="provided Layer Shell helper",
                )
            broken = temporary / "broken-helper.so"
            broken.symlink_to(temporary / "missing.so")
            with self.assertRaisesRegex(
                KitCommonError, "symbolic link"
            ):
                read_helper_file(
                    broken,
                    expected_arch="x86_64",
                    label="provided Layer Shell helper",
                )

    def test_read_helper_rejects_symlink_parent_components(self) -> None:
        with _temp_dir("arm57-symlink-parent-") as temporary:
            real_dir = temporary / "real-helper-dir"
            real_dir.mkdir()
            _write_synthetic_helper(
                real_dir / "helper.so", "x86_64"
            )
            linked_parent = temporary / "linked-helper-dir"
            linked_parent.symlink_to(
                real_dir, target_is_directory=True
            )
            broken_parent = temporary / "broken-parent"
            broken_parent.symlink_to(temporary / "missing-dir")
            outer = temporary / "outer"
            outer.mkdir()
            nested_target = temporary / "nested-target"
            nested_target.mkdir()
            _write_synthetic_helper(
                nested_target / "helper.so", "x86_64"
            )
            nested_link = outer / "nested-link"
            nested_link.symlink_to(
                nested_target, target_is_directory=True
            )
            cases = (
                linked_parent / "helper.so",
                broken_parent / "helper.so",
                nested_link / "helper.so",
            )
            for helper_path in cases:
                with self.subTest(path=helper_path):
                    with patch.object(
                        kit_common,
                        "read_regular_file",
                        side_effect=AssertionError(
                            "must not read through parent symlink"
                        ),
                    ):
                        with self.assertRaisesRegex(
                            KitCommonError, "symbolic link"
                        ):
                            read_helper_file(
                                helper_path,
                                expected_arch="x86_64",
                                label="provided Layer Shell helper",
                            )

    def test_read_helper_rejects_dotdot_before_normalization(self) -> None:
        with _temp_dir("arm57-dotdot-helper-") as temporary:
            dots = temporary / "dots"
            dots.mkdir()
            # Lexical abspath(link/../helper.so) would be dots/helper.so,
            # while OS resolution follows link then '..' to dots/deep/helper.so.
            deep_inner = dots / "deep" / "inner"
            deep_inner.mkdir(parents=True)
            _write_synthetic_helper(dots / "helper.so", "x86_64")
            _write_synthetic_helper(
                dots / "deep" / "helper.so", "x86_64"
            )
            link = dots / "link"
            link.symlink_to(deep_inner, target_is_directory=True)
            path = dots / "link" / ".." / "helper.so"
            with patch.object(
                kit_common,
                "read_regular_file",
                side_effect=AssertionError(
                    "must not read path containing '..'"
                ),
            ):
                with self.assertRaisesRegex(
                    KitCommonError, r"must not contain '\.\.'"
                ):
                    read_helper_file(
                        path,
                        expected_arch="x86_64",
                        label="provided Layer Shell helper",
                    )


@unittest.skipUnless(
    CORE_REPO.is_dir(), "Coinpaper Core repository is unavailable"
)
class ReleaseKitToolsTests(unittest.TestCase):
    def _build(
        self,
        output: Path,
        *,
        arch: str,
        helper: Path | None,
    ) -> subprocess.CompletedProcess:
        args = [
            "--core-repo",
            str(CORE_REPO),
            "--output-dir",
            str(output),
            "--arch",
            arch,
        ]
        if helper is not None:
            args.extend(["--helper", str(helper)])
        return _run_tool(BUILD_SCRIPT, args)

    def _check(
        self,
        archive: Path,
        *,
        arch: str | None = None,
        helper: Path | None = None,
    ) -> subprocess.CompletedProcess:
        args = [
            "--archive",
            str(archive),
            "--core-repo",
            str(CORE_REPO),
        ]
        if arch is not None:
            args.extend(["--arch", arch])
        if helper is not None:
            args.extend(["--helper", str(helper)])
        return _run_tool(CHECK_SCRIPT, args)

    def test_two_independent_x86_64_builds_are_reproducible(self) -> None:
        with _temp_dir("arm57-x86-build-") as temporary:
            helper = _write_synthetic_helper(
                temporary / "ready-x86_64-helper.so",
                "x86_64",
            )
            out1 = temporary / "out1"
            out2 = temporary / "out2"
            first = self._build(
                out1, arch="x86_64", helper=helper
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            second = self._build(
                out2, arch="x86_64", helper=helper
            )
            self.assertEqual(second.returncode, 0, second.stderr)
            archive = out1 / archive_name("x86_64")
            checksum = out1 / checksum_name("x86_64")
            self.assertEqual(archive.name, "coinpaper-wayland-install-0.1.0.zip")
            self.assertEqual(checksum.name, archive.name + ".sha256")
            self.assertEqual(
                archive.read_bytes(),
                (out2 / archive.name).read_bytes(),
            )
            self.assertEqual(
                checksum.read_bytes(),
                (out2 / checksum.name).read_bytes(),
            )
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            self.assertEqual(
                checksum.read_text(encoding="utf-8"),
                f"{digest}  {archive.name}\n",
            )
            with zipfile.ZipFile(archive) as bundle:
                names = bundle.namelist()
                self.assertEqual(names, sorted(names))
                prefix = kit_root_name("x86_64") + "/"
                self.assertTrue(
                    all(name.startswith(prefix) for name in names)
                )
                manifest = json.loads(
                    bundle.read(prefix + "manifest.json")
                )
                helper_rel = helper_relative_path(
                    (PROJECT_ROOT / HELPER_SOURCE_PATH).read_bytes()
                )
                self.assertEqual(manifest["schema"], 2)
                self.assertEqual(manifest["arch"], "x86_64")
                self.assertEqual(
                    bundle.read(prefix + helper_rel),
                    helper.read_bytes(),
                )
                libraries = [
                    name
                    for name in names
                    if ".so" in Path(name).name
                ]
                self.assertEqual(
                    libraries, [prefix + helper_rel]
                )
            checked = self._check(
                archive, arch="x86_64", helper=helper
            )
            self.assertEqual(
                checked.returncode, 0, checked.stderr + checked.stdout
            )
            self.assertIn("Release kit verified", checked.stdout)
            self.assertIn("x86_64", checked.stdout)

    def test_native_default_build_and_cross_arch_helper_rules(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "arm57_build_install_kit", BUILD_SCRIPT
        )
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        build_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build_module)
        native = host_arch()
        other = "aarch64" if native == "x86_64" else "x86_64"
        with _temp_dir("arm57-native-build-") as temporary:
            native_helper = _write_synthetic_helper(
                temporary / "native-helper-custom-name.so",
                native,
            )
            output = temporary / "native-out"
            with patch(
                "coinpaper_wayland.adapters.layer_shell.build_helper",
                return_value=native_helper,
            ) as build_helper_mock:
                archive, checksum = build_module.build_kit(
                    CORE_REPO, output
                )
            build_helper_mock.assert_called_once()
            manifest = verify_kit_from_archive(
                archive, kit_root_name(native)
            )
            self.assertEqual(manifest["schema"], 2)
            self.assertEqual(manifest["arch"], native)
            self.assertEqual(archive.name, archive_name(native))

            foreign_out = temporary / "foreign-out"
            foreign_helper = _write_synthetic_helper(
                temporary / "foreign-helper.so", other
            )
            with patch(
                "coinpaper_wayland.adapters.layer_shell.build_helper",
                return_value=foreign_helper,
            ):
                with self.assertRaisesRegex(
                    RuntimeError, "architecture mismatch"
                ):
                    build_module.build_kit(CORE_REPO, foreign_out)
            self.assertFalse(foreign_out.exists())

            cross_out = temporary / "cross-out"
            cross_out.mkdir()
            sentinel = cross_out / archive_name(other)
            sentinel_checksum = cross_out / checksum_name(other)
            sentinel.write_bytes(b"existing archive\n")
            sentinel_checksum.write_bytes(b"existing checksum\n")
            with patch(
                "coinpaper_wayland.adapters.layer_shell.build_helper",
                side_effect=AssertionError("must not use cached helper"),
            ):
                with self.assertRaisesRegex(
                    RuntimeError, "requires --helper"
                ):
                    build_module.build_kit(
                        CORE_REPO, cross_out, arch=other
                    )
            self.assertEqual(
                sentinel.read_bytes(), b"existing archive\n"
            )
            self.assertEqual(
                sentinel_checksum.read_bytes(), b"existing checksum\n"
            )

    def test_modeled_aarch64_build_check_and_naming(self) -> None:
        with _temp_dir("arm57-aarch-build-") as temporary:
            helper = _write_synthetic_helper(
                temporary / "modeled-aarch64-helper.so",
                "aarch64",
            )
            output = temporary / "arm-out"
            result = self._build(
                output, arch="aarch64", helper=helper
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            archive = output / "coinpaper-wayland-install-0.1.0-aarch64.zip"
            checksum = output / (
                "coinpaper-wayland-install-0.1.0-aarch64.zip.sha256"
            )
            self.assertTrue(archive.is_file())
            self.assertTrue(checksum.is_file())
            with zipfile.ZipFile(archive) as bundle:
                names = bundle.namelist()
                prefix = "coinpaper-wayland-0.1.0-aarch64/"
                self.assertTrue(
                    all(name.startswith(prefix) for name in names)
                )
                manifest = json.loads(
                    bundle.read(prefix + "manifest.json")
                )
                self.assertEqual(manifest["schema"], 2)
                self.assertEqual(manifest["arch"], "aarch64")
                helper_rel = helper_relative_path(
                    (PROJECT_ROOT / HELPER_SOURCE_PATH).read_bytes()
                )
                self.assertEqual(
                    bundle.read(prefix + helper_rel),
                    helper.read_bytes(),
                )
            checked = self._check(
                archive, arch="aarch64", helper=helper
            )
            self.assertEqual(
                checked.returncode, 0, checked.stderr + checked.stdout
            )
            self.assertIn("Release kit verified", checked.stdout)
            self.assertIn("aarch64", checked.stdout)

            wrong_arch = self._check(
                archive, arch="x86_64", helper=helper
            )
            self.assertNotEqual(wrong_arch.returncode, 0)
            self.assertIn(
                "does not match --arch", wrong_arch.stderr
            )
            no_helper_arch = (
                "aarch64" if host_arch() == "x86_64" else "x86_64"
            )
            no_helper_out = temporary / "cross-no-helper"
            cross = self._build(
                no_helper_out, arch=no_helper_arch, helper=None
            )
            self.assertNotEqual(cross.returncode, 0)
            self.assertIn("requires --helper", cross.stderr)
            self.assertFalse(no_helper_out.exists())

    def test_build_errors_preserve_existing_outputs(self) -> None:
        with _temp_dir("arm57-preserve-") as temporary:
            output = temporary / "output"
            output.mkdir()
            sentinels = {
                output / archive_name("x86_64"): b"keep x86 zip\n",
                output / checksum_name("x86_64"): b"keep x86 sum\n",
                output / archive_name("aarch64"): b"keep arm zip\n",
                output / checksum_name("aarch64"): b"keep arm sum\n",
            }
            for path, data in sentinels.items():
                path.write_bytes(data)
            valid_x86 = _write_synthetic_helper(
                temporary / "valid-x86.so", "x86_64"
            )
            valid_arm = _write_synthetic_helper(
                temporary / "valid-arm.so", "aarch64"
            )
            corrupted = temporary / "corrupted.so"
            corrupted.write_bytes(b"\x7fELF")
            symlink_helper = temporary / "symlink-helper.so"
            symlink_helper.symlink_to(valid_x86)
            parent_target = temporary / "helper-parent-target"
            parent_target.mkdir()
            _write_synthetic_helper(
                parent_target / "helper.so", "x86_64"
            )
            parent_link = temporary / "helper-parent-link"
            parent_link.symlink_to(
                parent_target, target_is_directory=True
            )
            bad_rpath = _write_synthetic_helper(
                temporary / "rpath-helper.so",
                "x86_64",
                rpath="/tmp/qt-sdk/lib",
            )
            cases = (
                (
                    "corrupted-elf",
                    "x86_64",
                    corrupted,
                    "invalid",
                ),
                (
                    "symlink-helper",
                    "x86_64",
                    symlink_helper,
                    "symbolic link",
                ),
                (
                    "symlink-parent",
                    "x86_64",
                    parent_link / "helper.so",
                    "symbolic link",
                ),
                (
                    "arch-mismatch-aarch-with-x86",
                    "aarch64",
                    valid_x86,
                    "architecture mismatch",
                ),
                (
                    "arch-mismatch-x86-with-aarch",
                    "x86_64",
                    valid_arm,
                    "architecture mismatch",
                ),
                (
                    "rpath-build-path",
                    "x86_64",
                    bad_rpath,
                    "RPATH/RUNPATH",
                ),
            )
            for label, arch, helper, error_fragment in cases:
                with self.subTest(case=label):
                    result = self._build(
                        output, arch=arch, helper=helper
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(error_fragment, result.stderr)
                    for path, data in sentinels.items():
                        self.assertEqual(path.read_bytes(), data, path)
                    self.assertEqual(
                        sorted(path.name for path in output.iterdir()),
                        sorted(path.name for path in sentinels),
                    )
            missing_helper_arch = (
                "aarch64" if host_arch() == "x86_64" else "x86_64"
            )
            result = self._build(
                output, arch=missing_helper_arch, helper=None
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("requires --helper", result.stderr)
            for path, data in sentinels.items():
                self.assertEqual(path.read_bytes(), data, path)

    def test_both_commands_reject_symlink_and_dotdot_helper_paths(
        self,
    ) -> None:
        with _temp_dir("arm57-cli-helper-paths-") as temporary:
            valid_dir = temporary / "valid"
            valid_dir.mkdir()
            valid_helper = _write_synthetic_helper(
                valid_dir / "helper.so", "x86_64"
            )
            good_out = temporary / "good-out"
            built = self._build(
                good_out, arch="x86_64", helper=valid_helper
            )
            self.assertEqual(built.returncode, 0, built.stderr)
            good_archive = good_out / archive_name("x86_64")
            good_checksum = good_out / checksum_name("x86_64")
            original_archive = good_archive.read_bytes()
            original_checksum = good_checksum.read_bytes()

            direct_link = temporary / "direct-helper.so"
            direct_link.symlink_to(valid_helper)

            parent_real = temporary / "parent-real"
            parent_real.mkdir()
            _write_synthetic_helper(
                parent_real / "helper.so", "x86_64"
            )
            parent_link = temporary / "parent-link"
            parent_link.symlink_to(
                parent_real, target_is_directory=True
            )
            parent_path = parent_link / "helper.so"

            dots = temporary / "dots"
            dots.mkdir()
            deep_inner = dots / "deep" / "inner"
            deep_inner.mkdir(parents=True)
            _write_synthetic_helper(dots / "helper.so", "x86_64")
            _write_synthetic_helper(
                dots / "deep" / "helper.so", "x86_64"
            )
            dotdot_link = dots / "link"
            dotdot_link.symlink_to(
                deep_inner, target_is_directory=True
            )
            dotdot_path = dotdot_link / ".." / "helper.so"

            cases = (
                ("direct-symlink", direct_link, "symbolic link"),
                ("parent-symlink", parent_path, "symbolic link"),
                ("symlink-before-dotdot", dotdot_path, ".."),
            )
            for label, bad_helper, fragment in cases:
                with self.subTest(case=label):
                    output = temporary / f"build-{label}"
                    output.mkdir()
                    archive_path = output / archive_name("x86_64")
                    checksum_path = output / checksum_name("x86_64")
                    archive_sentinel = b"keep archive\n"
                    checksum_sentinel = b"keep checksum\n"
                    archive_path.write_bytes(archive_sentinel)
                    checksum_path.write_bytes(checksum_sentinel)
                    build_result = self._build(
                        output, arch="x86_64", helper=bad_helper
                    )
                    self.assertNotEqual(build_result.returncode, 0)
                    self.assertIn(fragment, build_result.stderr)
                    self.assertEqual(
                        archive_path.read_bytes(), archive_sentinel
                    )
                    self.assertEqual(
                        checksum_path.read_bytes(), checksum_sentinel
                    )
                    self.assertEqual(
                        sorted(path.name for path in output.iterdir()),
                        sorted(
                            [archive_path.name, checksum_path.name]
                        ),
                    )
                    check_result = self._check(
                        good_archive,
                        arch="x86_64",
                        helper=bad_helper,
                    )
                    self.assertNotEqual(check_result.returncode, 0)
                    self.assertIn(fragment, check_result.stderr)
                    self.assertEqual(
                        good_archive.read_bytes(), original_archive
                    )
                    self.assertEqual(
                        good_checksum.read_bytes(), original_checksum
                    )

    def test_checksum_replace_failure_restores_previous_pair(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "arm57_build_rollback", BUILD_SCRIPT
        )
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        build_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build_module)
        with _temp_dir("arm57-pair-rollback-") as temporary:
            helper = _write_synthetic_helper(
                temporary / "helper.so", "x86_64"
            )
            archive_name_value = archive_name("x86_64")
            checksum_name_value = checksum_name("x86_64")

            # Existing regular pair must be restored byte-for-byte.
            output = temporary / "existing-regular"
            output.mkdir()
            archive_path = output / archive_name_value
            checksum_path = output / checksum_name_value
            old_archive = b"previous archive sentinel\n"
            old_checksum = b"previous checksum sentinel\n"
            archive_path.write_bytes(old_archive)
            checksum_path.write_bytes(old_checksum)
            real_replace = os.replace

            def failing_checksum_replace(source, destination):
                if Path(destination) == checksum_path:
                    raise OSError(
                        "simulated checksum os.replace failure"
                    )
                return real_replace(source, destination)

            with patch.object(
                build_module.os,
                "replace",
                side_effect=failing_checksum_replace,
            ):
                with self.assertRaises(OSError) as raised:
                    build_module.build_kit(
                        CORE_REPO,
                        output,
                        arch="x86_64",
                        helper=helper,
                    )
            self.assertIn(
                "simulated checksum os.replace failure",
                str(raised.exception),
            )
            self.assertEqual(archive_path.read_bytes(), old_archive)
            self.assertEqual(checksum_path.read_bytes(), old_checksum)
            self.assertEqual(
                sorted(path.name for path in output.iterdir()),
                sorted([archive_name_value, checksum_name_value]),
            )

            # Existing symlink pair must be restored as symlinks without
            # touching their targets.
            symlink_output = temporary / "existing-symlinks"
            symlink_output.mkdir()
            victims = temporary / "victims"
            victims.mkdir()
            archive_victim = victims / "old-archive-target"
            checksum_victim = victims / "old-checksum-target"
            archive_victim.write_bytes(b"victim archive\n")
            checksum_victim.write_bytes(b"victim checksum\n")
            symlink_archive = symlink_output / archive_name_value
            symlink_checksum = symlink_output / checksum_name_value
            symlink_archive.symlink_to(archive_victim)
            symlink_checksum.symlink_to(checksum_victim)

            def failing_symlink_checksum_replace(
                source, destination
            ):
                if Path(destination) == symlink_checksum:
                    raise OSError(
                        "simulated checksum os.replace failure"
                    )
                return real_replace(source, destination)

            with patch.object(
                build_module.os,
                "replace",
                side_effect=failing_symlink_checksum_replace,
            ):
                with self.assertRaises(OSError):
                    build_module.build_kit(
                        CORE_REPO,
                        symlink_output,
                        arch="x86_64",
                        helper=helper,
                    )
            self.assertTrue(symlink_archive.is_symlink())
            self.assertTrue(symlink_checksum.is_symlink())
            self.assertEqual(
                os.readlink(symlink_archive), str(archive_victim)
            )
            self.assertEqual(
                os.readlink(symlink_checksum), str(checksum_victim)
            )
            self.assertEqual(
                archive_victim.read_bytes(), b"victim archive\n"
            )
            self.assertEqual(
                checksum_victim.read_bytes(), b"victim checksum\n"
            )

            # Empty destination must not retain a new archive after the
            # checksum replacement failure.
            empty_output = temporary / "empty-output"
            empty_output.mkdir()
            empty_archive = empty_output / archive_name_value
            empty_checksum = empty_output / checksum_name_value

            def failing_empty_checksum_replace(
                source, destination
            ):
                if Path(destination) == empty_checksum:
                    raise OSError(
                        "simulated checksum os.replace failure"
                    )
                return real_replace(source, destination)

            with patch.object(
                build_module.os,
                "replace",
                side_effect=failing_empty_checksum_replace,
            ):
                with self.assertRaises(OSError):
                    build_module.build_kit(
                        CORE_REPO,
                        empty_output,
                        arch="x86_64",
                        helper=helper,
                    )
            self.assertFalse(empty_archive.exists())
            self.assertFalse(empty_checksum.exists())
            self.assertEqual(list(empty_output.iterdir()), [])

            # A subsequent successful replacement still produces a coherent
            # pair over the restored old files.
            archive_result, checksum_result = build_module.build_kit(
                CORE_REPO,
                output,
                arch="x86_64",
                helper=helper,
            )
            self.assertEqual(archive_result, archive_path)
            self.assertEqual(checksum_result, checksum_path)
            self.assertFalse(archive_path.is_symlink())
            self.assertFalse(checksum_path.is_symlink())
            digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
            self.assertEqual(
                checksum_path.read_text(encoding="utf-8"),
                f"{digest}  {archive_name_value}\n",
            )

    def test_check_release_detects_checksum_name_root_metadata_and_elf(
        self,
    ) -> None:
        with _temp_dir("arm57-check-negative-") as temporary:
            helper = _write_synthetic_helper(
                temporary / "helper-x86.so", "x86_64"
            )
            out = temporary / "out"
            built = self._build(
                out, arch="x86_64", helper=helper
            )
            self.assertEqual(built.returncode, 0, built.stderr)
            good_archive = out / archive_name("x86_64")
            good_checksum = out / checksum_name("x86_64")
            original_archive = good_archive.read_bytes()
            original_checksum = good_checksum.read_bytes()

            # Checksum mismatch.
            bad_sum_dir = temporary / "bad-sum"
            bad_sum_dir.mkdir()
            archive = bad_sum_dir / good_archive.name
            shutil.copy2(good_archive, archive)
            shutil.copy2(good_checksum, Path(f"{archive}.sha256"))
            Path(f"{archive}.sha256").write_text(
                "0" * 64 + f"  {archive.name}\n", encoding="utf-8"
            )
            result = self._check(
                archive, arch="x86_64", helper=helper
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("SHA-256 mismatch", result.stderr)

            # Unexpected archive name.
            wrong_name_dir = temporary / "wrong-name"
            wrong_name_dir.mkdir()
            wrong_archive = wrong_name_dir / "coinpaper-wayland.zip"
            shutil.copy2(good_archive, wrong_archive)
            _write_checksum(wrong_archive)
            result = self._check(
                wrong_archive, helper=helper
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unexpected release archive name", result.stderr)

            # Wrong root directory name.
            wrong_root_dir = temporary / "wrong-root"
            wrong_root_dir.mkdir()
            wrong_root = wrong_root_dir / good_archive.name
            _rewrite_zip(
                good_archive,
                wrong_root,
                root_name="coinpaper-wayland-0.1.0-wrong",
                mutate=lambda files: files,
            )
            _write_checksum(wrong_root)
            result = self._check(
                wrong_root, arch="x86_64", helper=helper
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unexpected root", result.stderr)

            # Schema 1 manifest is not accepted for new releases.
            legacy_dir = temporary / "legacy-manifest"
            legacy_dir.mkdir()
            legacy_archive = legacy_dir / good_archive.name

            def make_schema1(files: dict[str, bytes]) -> dict[str, bytes]:
                manifest = json.loads(
                    files["manifest.json"].decode("utf-8")
                )
                manifest["schema"] = 1
                manifest.pop("arch", None)
                files["manifest.json"] = (
                    json.dumps(
                        manifest,
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n"
                ).encode("utf-8")
                return files

            _rewrite_zip(
                good_archive,
                legacy_archive,
                mutate=make_schema1,
            )
            _write_checksum(legacy_archive)
            result = self._check(
                legacy_archive, arch="x86_64", helper=helper
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("schema 2", result.stderr)

            # Helper with invalid NEEDED data inside an otherwise consistent kit.
            bad_elf_dir = temporary / "bad-elf"
            bad_elf_dir.mkdir()
            bad_elf_archive = bad_elf_dir / good_archive.name
            helper_rel = helper_relative_path(
                (PROJECT_ROOT / HELPER_SOURCE_PATH).read_bytes()
            )
            bad_helper = _synthetic_helper_elf(
                "x86_64",
                needed=("libQt6Core.so.6",),
            )

            def make_bad_helper(files: dict[str, bytes]) -> dict[str, bytes]:
                files[helper_rel] = bad_helper
                manifest = json.loads(
                    files["manifest.json"].decode("utf-8")
                )
                for entry in manifest["files"]:
                    if entry["path"] == helper_rel:
                        entry["size"] = len(bad_helper)
                        entry["sha256"] = hashlib.sha256(
                            bad_helper
                        ).hexdigest()
                        break
                files["manifest.json"] = (
                    json.dumps(
                        manifest,
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n"
                ).encode("utf-8")
                return files

            _rewrite_zip(
                good_archive,
                bad_elf_archive,
                mutate=make_bad_helper,
            )
            _write_checksum(bad_elf_archive)
            result = self._check(
                bad_elf_archive, arch="x86_64", helper=helper
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing required NEEDED", result.stderr)

            self.assertEqual(good_archive.read_bytes(), original_archive)
            self.assertEqual(good_checksum.read_bytes(), original_checksum)

    def _build_universal(
        self,
        output: Path,
        helper_x86: Path,
        helper_arm: Path,
    ) -> subprocess.CompletedProcess:
        return _run_tool(
            BUILD_SCRIPT,
            [
                "--core-repo",
                str(CORE_REPO),
                "--output-dir",
                str(output),
                "--universal",
                "--helper-x86_64",
                str(helper_x86),
                "--helper-aarch64",
                str(helper_arm),
            ],
        )

    def _check_universal(
        self,
        archive: Path,
        helper_x86: Path,
        helper_arm: Path,
        extra_args: list[str] | None = None,
    ) -> subprocess.CompletedProcess:
        args = [
            "--archive",
            str(archive),
            "--core-repo",
            str(CORE_REPO),
            "--universal",
            "--helper-x86_64",
            str(helper_x86),
            "--helper-aarch64",
            str(helper_arm),
        ]
        if extra_args:
            args = extra_args + args
        return _run_tool(CHECK_SCRIPT, args)

    def _load_tool_module(self, name: str, path: Path):
        spec = importlib.util.spec_from_file_location(name, path)
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _run_main(
        self,
        module,
        args: list[str],
    ) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(
            stderr
        ):
            code = module.main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_universal_build_is_reproducible_and_checkable(self) -> None:
        with _temp_dir("arm582-universal-positive-") as temporary:
            helper_x86 = _write_synthetic_helper(
                temporary / "x86-helper.so", "x86_64"
            )
            helper_arm = _write_synthetic_helper(
                temporary / "arm-helper.so", "aarch64"
            )
            out1 = temporary / "out1"
            out2 = temporary / "out2"
            first = self._build_universal(
                out1, helper_x86, helper_arm
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            second = self._build_universal(
                out2, helper_x86, helper_arm
            )
            self.assertEqual(second.returncode, 0, second.stderr)
            archive = out1 / public_archive_name()
            checksum = out1 / public_checksum_name()
            self.assertEqual(
                archive.name, "coinpaper-wayland-install-0.1.0.zip"
            )
            self.assertEqual(checksum.name, archive.name + ".sha256")
            self.assertEqual(
                archive.read_bytes(),
                (out2 / archive.name).read_bytes(),
            )
            self.assertEqual(
                checksum.read_bytes(),
                (out2 / checksum.name).read_bytes(),
            )
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            self.assertEqual(
                checksum.read_text(encoding="utf-8"),
                f"{digest}  {archive.name}\n",
            )
            root = public_kit_root_name()
            prefix = root + "/"
            source = PROJECT_ROOT / HELPER_SOURCE_PATH
            expected_x86 = universal_helper_path(
                "x86_64", source.read_bytes()
            )
            expected_arm = universal_helper_path(
                "aarch64", source.read_bytes()
            )
            with zipfile.ZipFile(archive) as bundle:
                names = bundle.namelist()
                self.assertEqual(names, sorted(names))
                self.assertEqual(len(names), len(set(names)))
                self.assertTrue(
                    all(name.startswith(prefix) for name in names)
                )
                manifest = json.loads(
                    bundle.read(prefix + "manifest.json")
                )
                self.assertEqual(manifest["schema"], 3)
                self.assertNotIn("arch", manifest)
                self.assertEqual(
                    manifest["architectures"],
                    {
                        "x86_64": {"helper": expected_x86},
                        "aarch64": {"helper": expected_arm},
                    },
                )
                self.assertEqual(
                    bundle.read(prefix + expected_x86),
                    helper_x86.read_bytes(),
                )
                self.assertEqual(
                    bundle.read(prefix + expected_arm),
                    helper_arm.read_bytes(),
                )
                libraries = sorted(
                    name
                    for name in names
                    if ".so" in Path(name).name
                )
                self.assertEqual(
                    libraries,
                    sorted(
                        [
                            prefix + expected_x86,
                            prefix + expected_arm,
                        ]
                    ),
                )
                self.assertEqual(
                    names.count(prefix + "core.lock"), 1
                )
                core_entries = [
                    name
                    for name in names
                    if name.startswith(prefix + "core/")
                ]
                self.assertEqual(
                    len(core_entries), len(set(core_entries))
                )
            checked = self._check_universal(
                archive, helper_x86, helper_arm
            )
            self.assertEqual(
                checked.returncode, 0, checked.stderr + checked.stdout
            )
            self.assertIn("Release kit verified", checked.stdout)
            self.assertIn("universal x86_64+aarch64", checked.stdout)

            # Single-architecture mode must not accept a universal archive.
            single = _run_tool(
                CHECK_SCRIPT,
                [
                    "--archive",
                    str(archive),
                    "--core-repo",
                    str(CORE_REPO),
                    "--arch",
                    "x86_64",
                    "--helper",
                    str(helper_x86),
                ],
            )
            self.assertNotEqual(single.returncode, 0)
            self.assertIn("schema 2", single.stderr)

    def test_universal_cli_mode_incompatibilities(self) -> None:
        with _temp_dir("arm582-universal-cli-modes-") as temporary:
            helper_x86 = _write_synthetic_helper(
                temporary / "x86-helper.so", "x86_64"
            )
            helper_arm = _write_synthetic_helper(
                temporary / "arm-helper.so", "aarch64"
            )
            output = temporary / "output"
            output.mkdir()
            sentinels = {
                output / public_archive_name(): b"keep universal zip\n",
                output / public_checksum_name(): b"keep universal sum\n",
            }
            for path, data in sentinels.items():
                path.write_bytes(data)
            base_build = [
                "--core-repo",
                str(CORE_REPO),
                "--output-dir",
                str(output),
            ]
            build_cases = (
                (
                    "universal-with-arch",
                    [
                        "--universal",
                        "--arch",
                        "x86_64",
                        "--helper-x86_64",
                        str(helper_x86),
                        "--helper-aarch64",
                        str(helper_arm),
                    ],
                    "cannot be combined",
                ),
                (
                    "universal-with-helper",
                    [
                        "--universal",
                        "--helper",
                        str(helper_x86),
                        "--helper-x86_64",
                        str(helper_x86),
                        "--helper-aarch64",
                        str(helper_arm),
                    ],
                    "cannot be combined",
                ),
                (
                    "universal-missing-arm",
                    [
                        "--universal",
                        "--helper-x86_64",
                        str(helper_x86),
                    ],
                    "requires both",
                ),
                (
                    "universal-missing-x86",
                    [
                        "--universal",
                        "--helper-aarch64",
                        str(helper_arm),
                    ],
                    "requires both",
                ),
                (
                    "universal-no-helpers",
                    ["--universal"],
                    "requires both",
                ),
                (
                    "helpers-without-universal",
                    [
                        "--helper-x86_64",
                        str(helper_x86),
                        "--helper-aarch64",
                        str(helper_arm),
                    ],
                    "require --universal",
                ),
            )
            for label, args, fragment in build_cases:
                with self.subTest(case=label):
                    result = _run_tool(
                        BUILD_SCRIPT, base_build + args
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(fragment, result.stderr)
                    for path, data in sentinels.items():
                        self.assertEqual(path.read_bytes(), data, path)
                    self.assertEqual(
                        sorted(path.name for path in output.iterdir()),
                        sorted(path.name for path in sentinels),
                    )

            # Build a good universal archive, then check CLI incompatibilities.
            good_out = temporary / "good-out"
            built = self._build_universal(
                good_out, helper_x86, helper_arm
            )
            self.assertEqual(built.returncode, 0, built.stderr)
            archive = good_out / public_archive_name()
            checksum = good_out / public_checksum_name()
            original_archive = archive.read_bytes()
            original_checksum = checksum.read_bytes()
            check_base = [
                "--archive",
                str(archive),
                "--core-repo",
                str(CORE_REPO),
            ]
            check_cases = (
                (
                    "check-universal-with-arch",
                    [
                        "--universal",
                        "--arch",
                        "x86_64",
                        "--helper-x86_64",
                        str(helper_x86),
                        "--helper-aarch64",
                        str(helper_arm),
                    ],
                    "cannot be combined",
                ),
                (
                    "check-universal-with-helper",
                    [
                        "--universal",
                        "--helper",
                        str(helper_x86),
                        "--helper-x86_64",
                        str(helper_x86),
                        "--helper-aarch64",
                        str(helper_arm),
                    ],
                    "cannot be combined",
                ),
                (
                    "check-universal-missing-helper",
                    [
                        "--universal",
                        "--helper-x86_64",
                        str(helper_x86),
                    ],
                    "requires both",
                ),
                (
                    "check-helpers-without-universal",
                    [
                        "--helper-x86_64",
                        str(helper_x86),
                        "--helper-aarch64",
                        str(helper_arm),
                    ],
                    "require --universal",
                ),
            )
            for label, args, fragment in check_cases:
                with self.subTest(case=label):
                    result = _run_tool(
                        CHECK_SCRIPT, check_base + args
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(fragment, result.stderr)
                    self.assertEqual(
                        archive.read_bytes(), original_archive
                    )
                    self.assertEqual(
                        checksum.read_bytes(), original_checksum
                    )

    def test_universal_helper_errors_preserve_existing_outputs(self) -> None:
        with _temp_dir("arm582-universal-errors-") as temporary:
            helper_x86 = _write_synthetic_helper(
                temporary / "x86-helper.so", "x86_64"
            )
            helper_arm = _write_synthetic_helper(
                temporary / "arm-helper.so", "aarch64"
            )
            corrupted = temporary / "corrupted.so"
            corrupted.write_bytes(b"\x7fELF")
            symlink_arm = temporary / "arm-link.so"
            symlink_arm.symlink_to(helper_arm)
            bad_needed_arm = _write_synthetic_helper(
                temporary / "bad-needed-arm.so",
                "aarch64",
                needed=("libQt6Core.so.6",),
            )
            bad_rpath_x86 = _write_synthetic_helper(
                temporary / "bad-rpath-x86.so",
                "x86_64",
                rpath="/tmp/qt-sdk/lib",
            )
            output = temporary / "output"
            output.mkdir()
            sentinels = {
                output / public_archive_name(): b"keep universal zip\n",
                output / public_checksum_name(): b"keep universal sum\n",
            }
            for path, data in sentinels.items():
                path.write_bytes(data)
            cases = (
                (
                    "corrupted-x86",
                    corrupted,
                    helper_arm,
                    "invalid",
                ),
                (
                    "corrupted-arm",
                    helper_x86,
                    corrupted,
                    "invalid",
                ),
                (
                    "swapped-helpers",
                    helper_arm,
                    helper_x86,
                    "architecture mismatch",
                ),
                (
                    "symlink-arm",
                    helper_x86,
                    symlink_arm,
                    "symbolic link",
                ),
                (
                    "bad-needed-arm",
                    helper_x86,
                    bad_needed_arm,
                    "missing required NEEDED",
                ),
                (
                    "bad-rpath-x86",
                    bad_rpath_x86,
                    helper_arm,
                    "RPATH/RUNPATH",
                ),
                (
                    "missing-arm-arg",
                    helper_x86,
                    None,
                    "requires both",
                ),
                (
                    "missing-arm-file",
                    helper_x86,
                    temporary / "does-not-exist.so",
                    "cannot read",
                ),
            )
            for label, x86, arm, fragment in cases:
                with self.subTest(case=label):
                    args = [
                        "--core-repo",
                        str(CORE_REPO),
                        "--output-dir",
                        str(output),
                        "--universal",
                        "--helper-x86_64",
                        str(x86),
                    ]
                    if arm is not None:
                        args.extend(
                            ["--helper-aarch64", str(arm)]
                        )
                    result = _run_tool(BUILD_SCRIPT, args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(fragment, result.stderr)
                    for path, data in sentinels.items():
                        self.assertEqual(path.read_bytes(), data, path)
                    self.assertEqual(
                        sorted(path.name for path in output.iterdir()),
                        sorted(path.name for path in sentinels),
                    )

    def test_universal_check_detects_missing_corrupted_and_swapped_helpers(
        self,
    ) -> None:
        with _temp_dir("arm582-universal-tamper-") as temporary:
            helper_x86 = _write_synthetic_helper(
                temporary / "x86-helper.so", "x86_64"
            )
            helper_arm = _write_synthetic_helper(
                temporary / "arm-helper.so", "aarch64"
            )
            good_out = temporary / "good-out"
            built = self._build_universal(
                good_out, helper_x86, helper_arm
            )
            self.assertEqual(built.returncode, 0, built.stderr)
            good_archive = good_out / public_archive_name()
            original_archive = good_archive.read_bytes()
            source = PROJECT_ROOT / HELPER_SOURCE_PATH
            x86_rel = universal_helper_path(
                "x86_64", source.read_bytes()
            )
            arm_rel = universal_helper_path(
                "aarch64", source.read_bytes()
            )

            def update_manifest_entries(
                files: dict[str, bytes],
                updates: dict[str, bytes],
            ) -> dict[str, bytes]:
                manifest = json.loads(
                    files["manifest.json"].decode("utf-8")
                )
                for relative, data in updates.items():
                    files[relative] = data
                    for entry in manifest["files"]:
                        if entry["path"] == relative:
                            entry["size"] = len(data)
                            entry["sha256"] = hashlib.sha256(
                                data
                            ).hexdigest()
                            break
                files["manifest.json"] = (
                    json.dumps(
                        manifest,
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n"
                ).encode("utf-8")
                return files

            cases = (
                (
                    "missing-arm-helper",
                    lambda files: {
                        key: value
                        for key, value in files.items()
                        if key != arm_rel
                    },
                    "missing files",
                ),
                (
                    "corrupted-arm-helper",
                    lambda files: update_manifest_entries(
                        files, {arm_rel: b"\x7fELF"}
                    ),
                    "invalid aarch64 Layer Shell helper",
                ),
                (
                    "swapped-helpers",
                    lambda files: update_manifest_entries(
                        files,
                        {
                            x86_rel: helper_arm.read_bytes(),
                            arm_rel: helper_x86.read_bytes(),
                        },
                    ),
                    "architecture mismatch",
                ),
            )
            for index, (label, mutate, fragment) in enumerate(cases):
                with self.subTest(case=label):
                    bad_dir = temporary / f"bad-{index}"
                    bad_dir.mkdir()
                    bad_archive = bad_dir / public_archive_name()
                    _rewrite_zip(
                        good_archive, bad_archive, mutate=mutate
                    )
                    _write_checksum(bad_archive)
                    result = self._check_universal(
                        bad_archive, helper_x86, helper_arm
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(fragment, result.stderr)
            self.assertEqual(good_archive.read_bytes(), original_archive)

    def test_default_output_paths_keep_both_build_orders(self) -> None:
        build_module = self._load_tool_module(
            "arm582_build_defaults", BUILD_SCRIPT
        )
        check_module = self._load_tool_module(
            "arm582_check_defaults", CHECK_SCRIPT
        )
        for order in (
            ("universal", "x86_64"),
            ("x86_64", "universal"),
        ):
            with self.subTest(order="->".join(order)), _temp_dir(
                "arm582-default-paths-"
            ) as temporary:
                helper_x86 = _write_synthetic_helper(
                    temporary / "x86-helper.so", "x86_64"
                )
                helper_arm = _write_synthetic_helper(
                    temporary / "arm-helper.so", "aarch64"
                )
                dist_dir = temporary / "dist"
                universal_dir = dist_dir / "universal"
                with patch.object(
                    build_module, "DEFAULT_OUTPUT_DIR", dist_dir
                ), patch.object(
                    build_module,
                    "DEFAULT_UNIVERSAL_OUTPUT_DIR",
                    universal_dir,
                ), patch.object(
                    check_module,
                    "DEFAULT_ARCHIVE",
                    dist_dir / public_archive_name(),
                ), patch.object(
                    check_module,
                    "DEFAULT_UNIVERSAL_ARCHIVE",
                    universal_dir / public_archive_name(),
                ):
                    for mode in order:
                        if mode == "universal":
                            args = [
                                "--core-repo",
                                str(CORE_REPO),
                                "--universal",
                                "--helper-x86_64",
                                str(helper_x86),
                                "--helper-aarch64",
                                str(helper_arm),
                            ]
                        else:
                            args = [
                                "--core-repo",
                                str(CORE_REPO),
                                "--arch",
                                "x86_64",
                                "--helper",
                                str(helper_x86),
                            ]
                        code, _out, err = self._run_main(
                            build_module, args
                        )
                        self.assertEqual(code, 0, err)
                    single_archive = (
                        dist_dir / public_archive_name()
                    )
                    universal_archive = (
                        universal_dir / public_archive_name()
                    )
                    single_checksum = Path(f"{single_archive}.sha256")
                    universal_checksum = Path(
                        f"{universal_archive}.sha256"
                    )
                    for archive, checksum in (
                        (single_archive, single_checksum),
                        (universal_archive, universal_checksum),
                    ):
                        self.assertTrue(archive.is_file(), archive)
                        self.assertTrue(checksum.is_file(), checksum)
                        digest = hashlib.sha256(
                            archive.read_bytes()
                        ).hexdigest()
                        self.assertEqual(
                            checksum.read_text(encoding="utf-8"),
                            f"{digest}  {archive.name}\n",
                        )
                    self.assertNotEqual(
                        single_archive.read_bytes(),
                        universal_archive.read_bytes(),
                    )
                    with zipfile.ZipFile(single_archive) as bundle:
                        single_manifest = json.loads(
                            bundle.read(
                                public_kit_root_name()
                                + "/manifest.json"
                            )
                        )
                    with zipfile.ZipFile(universal_archive) as bundle:
                        universal_manifest = json.loads(
                            bundle.read(
                                public_kit_root_name()
                                + "/manifest.json"
                            )
                        )
                    self.assertEqual(single_manifest["schema"], 2)
                    self.assertEqual(universal_manifest["schema"], 3)
                    snapshots = {
                        path: path.read_bytes()
                        for path in (
                            single_archive,
                            single_checksum,
                            universal_archive,
                            universal_checksum,
                        )
                    }
                    code, out, err = self._run_main(
                        check_module,
                        [
                            "--core-repo",
                            str(CORE_REPO),
                            "--arch",
                            "x86_64",
                            "--helper",
                            str(helper_x86),
                        ],
                    )
                    self.assertEqual(code, 0, err)
                    self.assertIn("Release kit verified", out)
                    code, out, err = self._run_main(
                        check_module,
                        [
                            "--core-repo",
                            str(CORE_REPO),
                            "--universal",
                            "--helper-x86_64",
                            str(helper_x86),
                            "--helper-aarch64",
                            str(helper_arm),
                        ],
                    )
                    self.assertEqual(code, 0, err)
                    self.assertIn("universal x86_64+aarch64", out)
                    for path, data in snapshots.items():
                        self.assertEqual(
                            path.read_bytes(), data, path
                        )

    def test_explicit_output_and_archive_override_defaults(self) -> None:
        build_module = self._load_tool_module(
            "arm582_build_explicit", BUILD_SCRIPT
        )
        check_module = self._load_tool_module(
            "arm582_check_explicit", CHECK_SCRIPT
        )
        with _temp_dir("arm582-explicit-priority-") as temporary:
            helper_x86 = _write_synthetic_helper(
                temporary / "x86-helper.so", "x86_64"
            )
            helper_arm = _write_synthetic_helper(
                temporary / "arm-helper.so", "aarch64"
            )
            default_dist = temporary / "default-dist"
            default_universal = default_dist / "universal"
            single_out = temporary / "custom-single"
            universal_out = temporary / "custom-universal"
            with patch.object(
                build_module, "DEFAULT_OUTPUT_DIR", default_dist
            ), patch.object(
                build_module,
                "DEFAULT_UNIVERSAL_OUTPUT_DIR",
                default_universal,
            ):
                code, _out, err = self._run_main(
                    build_module,
                    [
                        "--core-repo",
                        str(CORE_REPO),
                        "--output-dir",
                        str(single_out),
                        "--arch",
                        "x86_64",
                        "--helper",
                        str(helper_x86),
                    ],
                )
                self.assertEqual(code, 0, err)
                code, _out, err = self._run_main(
                    build_module,
                    [
                        "--core-repo",
                        str(CORE_REPO),
                        "--output-dir",
                        str(universal_out),
                        "--universal",
                        "--helper-x86_64",
                        str(helper_x86),
                        "--helper-aarch64",
                        str(helper_arm),
                    ],
                )
                self.assertEqual(code, 0, err)
            self.assertFalse(default_dist.exists())
            single_archive = single_out / public_archive_name()
            universal_archive = universal_out / public_archive_name()
            self.assertTrue(single_archive.is_file())
            self.assertTrue(universal_archive.is_file())
            missing_default_single = (
                temporary / "missing-default-dist"
            )
            missing_default_universal = (
                temporary / "missing-default-universal"
            )
            with patch.object(
                check_module,
                "DEFAULT_ARCHIVE",
                missing_default_single / public_archive_name(),
            ), patch.object(
                check_module,
                "DEFAULT_UNIVERSAL_ARCHIVE",
                missing_default_universal / public_archive_name(),
            ):
                for args in (
                    [
                        "--core-repo",
                        str(CORE_REPO),
                        "--archive",
                        str(single_archive),
                        "--arch",
                        "x86_64",
                        "--helper",
                        str(helper_x86),
                    ],
                    [
                        "--core-repo",
                        str(CORE_REPO),
                        "--archive",
                        str(universal_archive),
                        "--universal",
                        "--helper-x86_64",
                        str(helper_x86),
                        "--helper-aarch64",
                        str(helper_arm),
                    ],
                ):
                    code, out, err = self._run_main(
                        check_module, args
                    )
                    self.assertEqual(code, 0, err)
                    self.assertIn("Release kit verified", out)
            self.assertFalse(missing_default_single.exists())
            self.assertFalse(missing_default_universal.exists())


def verify_kit_from_archive(archive: Path, expected_root: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="arm57-verify-") as temporary:
        target = Path(temporary)
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                if info.is_dir():
                    continue
                member = Path(info.filename)
                if member.is_absolute() or ".." in member.parts:
                    raise AssertionError(f"unsafe path: {info.filename}")
                destination = target / member
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(bundle.read(info))
                mode = (info.external_attr >> 16) & 0o777
                os.chmod(destination, mode or 0o644)
        return verify_kit(target / expected_root)


if __name__ == "__main__":
    unittest.main()
