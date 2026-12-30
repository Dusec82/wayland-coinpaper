"""Targeted tests for pure-stdlib helper ELF architecture checks.

Every ELF fixture in this file is SYNTHETIC: headers are constructed in
memory or written to temporary files as inert bytes. They are never executed,
loaded with ctypes, or passed to ldd/Qt or any external program.
"""

from __future__ import annotations

import ast
import os
import stat
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coinpaper_wayland import helper_arch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = PROJECT_ROOT / "coinpaper_wayland" / "helper_arch.py"


def synthetic_elf_header(
    *,
    magic: bytes = b"\x7fELF",
    elf_class: int = 2,
    data_encoding: int = 1,
    ident_version: int = 1,
    elf_type: int = 3,
    machine: int = 62,
    version: int = 1,
    header_size: int = 64,
    extra: bytes = b"",
) -> bytes:
    """Return a SYNTHETIC ELF64 header for parser tests only."""
    ident = bytearray(16)
    ident[:4] = magic
    ident[4] = elf_class
    ident[5] = data_encoding
    ident[6] = ident_version
    ident[7] = 0  # EI_OSABI (SYSV)
    header = struct.pack(
        "<16sHHIQQQIHHHHHH",
        bytes(ident),
        elf_type,
        machine,
        version,
        0,  # e_entry
        0, 0,  # e_phoff, e_shoff
        0,  # e_flags
        header_size,
        0, 0, 0, 0, 0,
    )
    assert len(header) == 64
    return header + extra


SYNTHETIC_X86_64_HEADER = synthetic_elf_header(machine=62)
SYNTHETIC_AARCH64_HEADER = synthetic_elf_header(machine=183)


class ArchitectureNormalizationTests(unittest.TestCase):
    def test_common_aliases_are_normalized(self) -> None:
        for value in (
            "x86_64",
            "x86-64",
            "amd64",
            "AMD64",
            "x64",
            " X86_64 ",
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    helper_arch.normalize_arch(value), "x86_64"
                )
        for value in (
            "aarch64",
            "ARM64",
            "arm64",
            " AArch64 ",
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    helper_arch.normalize_arch(value), "aarch64"
                )

    def test_unknown_or_invalid_architecture_is_rejected(self) -> None:
        for value in (
            "",
            "   ",
            "i386",
            "i686",
            "armv7l",
            "riscv64",
            "ppc64le",
            "mips64",
            "arm64e",
        ):
            with self.subTest(value=value):
                with self.assertRaises(helper_arch.HelperArchError):
                    helper_arch.normalize_arch(value)
        for value in (None, 62, b"x86_64"):
            with self.subTest(value=value):
                with self.assertRaises(helper_arch.HelperArchError):
                    helper_arch.normalize_arch(value)

    def test_host_arch_uses_aliases_and_platform_machine(self) -> None:
        self.assertEqual(helper_arch.host_arch("amd64"), "x86_64")
        self.assertEqual(helper_arch.host_arch("arm64"), "aarch64")
        with patch.object(
            helper_arch.platform, "machine", return_value="aarch64"
        ):
            self.assertEqual(helper_arch.host_arch(), "aarch64")
        with patch.object(
            helper_arch.platform, "machine", return_value="sparc64"
        ):
            with self.assertRaises(helper_arch.HelperArchError):
                helper_arch.host_arch()


class ELFHeaderTests(unittest.TestCase):
    def test_valid_synthetic_headers(self) -> None:
        self.assertEqual(
            helper_arch.elf_arch(SYNTHETIC_X86_64_HEADER), "x86_64"
        )
        self.assertEqual(
            helper_arch.elf_arch(SYNTHETIC_AARCH64_HEADER), "aarch64"
        )
        # Extra trailing bytes are ignored; the header is the first 64 bytes.
        self.assertEqual(
            helper_arch.elf_arch(
                SYNTHETIC_AARCH64_HEADER + b"SYNTHETIC-TRAILING-DATA"
            ),
            "aarch64",
        )
        self.assertEqual(
            helper_arch.elf_arch(bytearray(SYNTHETIC_X86_64_HEADER)),
            "x86_64",
        )
        self.assertEqual(
            helper_arch.elf_arch(memoryview(SYNTHETIC_AARCH64_HEADER)),
            "aarch64",
        )

    def test_truncated_synthetic_header_is_rejected(self) -> None:
        for size in (0, 1, 4, 15, 16, 32, 63):
            with self.subTest(size=size):
                with self.assertRaises(helper_arch.HelperArchError):
                    helper_arch.elf_arch(
                        SYNTHETIC_X86_64_HEADER[:size]
                    )

    def test_malformed_synthetic_headers_are_rejected(self) -> None:
        cases = {
            "wrong magic": synthetic_elf_header(magic=b"NOPE"),
            "ELF32 class": synthetic_elf_header(elf_class=1),
            "big endian": synthetic_elf_header(data_encoding=2),
            "bad ident version": synthetic_elf_header(ident_version=0),
            "ET_REL": synthetic_elf_header(elf_type=1),
            "ET_EXEC": synthetic_elf_header(elf_type=2),
            "ET_CORE": synthetic_elf_header(elf_type=4),
            "bad e_version": synthetic_elf_header(version=2),
            "bad e_ehsize 0": synthetic_elf_header(header_size=0),
            "bad e_ehsize 63": synthetic_elf_header(header_size=63),
            "bad e_ehsize 65": synthetic_elf_header(header_size=65),
            "unknown machine 0": synthetic_elf_header(machine=0),
            "unknown machine i386": synthetic_elf_header(machine=3),
            "unknown machine ARM32": synthetic_elf_header(machine=40),
            "unknown machine 999": synthetic_elf_header(machine=999),
        }
        for label, header in cases.items():
            with self.subTest(case=label):
                with self.assertRaises(helper_arch.HelperArchError):
                    helper_arch.elf_arch(header)

    def test_non_bytes_header_is_rejected(self) -> None:
        for value in (None, "ELF", 62, ["ELF"]):
            with self.subTest(value=value):
                with self.assertRaises(helper_arch.HelperArchError):
                    helper_arch.elf_arch(value)  # type: ignore[arg-type]

    def test_header_verification_accepts_match_and_rejects_mismatch(self) -> None:
        self.assertEqual(
            helper_arch.verify_helper_header(
                SYNTHETIC_X86_64_HEADER, "amd64"
            ),
            "x86_64",
        )
        self.assertEqual(
            helper_arch.verify_helper_header(
                SYNTHETIC_AARCH64_HEADER, "ARM64"
            ),
            "aarch64",
        )
        for header, expected in (
            (SYNTHETIC_X86_64_HEADER, "aarch64"),
            (SYNTHETIC_AARCH64_HEADER, "x86_64"),
        ):
            with self.subTest(expected=expected):
                with self.assertRaises(helper_arch.HelperArchError):
                    helper_arch.verify_helper_header(header, expected)
        with self.assertRaises(helper_arch.HelperArchError):
            helper_arch.verify_helper_header(
                SYNTHETIC_X86_64_HEADER, "i686"
            )


class HelperFileTests(unittest.TestCase):
    def test_reads_synthetic_files_without_executing_or_modifying(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-helper-arch-test-"
        ) as temporary:
            root = Path(temporary)
            cases = (
                ("synthetic-x86_64-helper.so", SYNTHETIC_X86_64_HEADER, "x86_64"),
                (
                    "synthetic-aarch64-helper.so",
                    SYNTHETIC_AARCH64_HEADER + b"SYNTHETIC-DATA",
                    "aarch64",
                ),
            )
            for name, data, expected in cases:
                with self.subTest(name=name):
                    path = root / name
                    path.write_bytes(data)
                    os.chmod(path, 0o644)
                    self.assertEqual(
                        stat.S_IMODE(path.stat().st_mode), 0o644
                    )
                    self.assertEqual(
                        helper_arch.read_helper_arch(path), expected
                    )
                    self.assertEqual(
                        helper_arch.read_helper_arch(str(path)), expected
                    )
                    self.assertEqual(
                        helper_arch.verify_helper_arch(
                            path, expected.upper()
                        ),
                        expected,
                    )
                    self.assertEqual(path.read_bytes(), data)
                    self.assertEqual(
                        stat.S_IMODE(path.stat().st_mode), 0o644
                    )

    def test_file_mismatch_and_truncated_file_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-helper-arch-test-"
        ) as temporary:
            root = Path(temporary)
            x86_path = root / "synthetic-x86-helper.so"
            x86_path.write_bytes(SYNTHETIC_X86_64_HEADER)
            arm_path = root / "synthetic-arm-helper.so"
            arm_path.write_bytes(SYNTHETIC_AARCH64_HEADER)
            truncated = root / "synthetic-truncated-helper.so"
            truncated.write_bytes(SYNTHETIC_X86_64_HEADER[:63])

            with self.assertRaises(helper_arch.HelperArchError):
                helper_arch.verify_helper_arch(x86_path, "aarch64")
            with self.assertRaises(helper_arch.HelperArchError):
                helper_arch.verify_helper_arch(arm_path, "x86_64")
            with self.assertRaises(helper_arch.HelperArchError):
                helper_arch.read_helper_arch(truncated)

    def test_missing_file_raises_os_error(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-helper-arch-test-"
        ) as temporary:
            missing = Path(temporary) / "synthetic-missing-helper.so"
            with self.assertRaises(FileNotFoundError):
                helper_arch.read_helper_arch(missing)


class ModuleIsolationTests(unittest.TestCase):
    def test_module_is_stdlib_only_and_has_no_loading_or_process_calls(self) -> None:
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        allowed_imports = {"__future__", "os", "platform", "struct"}
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertLessEqual(imported, allowed_imports)
        forbidden_calls = {
            "eval",
            "exec",
            "compile",
            "__import__",
            "CDLL",
            "LoadLibrary",
            "Popen",
            "run",
            "check_call",
            "check_output",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                function = node.func
                name = (
                    function.id
                    if isinstance(function, ast.Name)
                    else function.attr
                    if isinstance(function, ast.Attribute)
                    else ""
                )
                self.assertNotIn(name, forbidden_calls)
                if isinstance(function, ast.Attribute):
                    self.assertNotIn(
                        function.attr,
                        {
                            "system",
                            "popen",
                            "execv",
                            "execve",
                            "execvp",
                            "spawnv",
                            "spawnve",
                        },
                    )


if __name__ == "__main__":
    unittest.main()
