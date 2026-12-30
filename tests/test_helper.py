"""Unit tests for explicit Layer Shell helper preparation.

ELF headers in ``SyntheticHelperArchitectureTests`` are SYNTHETIC fixtures
built from bytes only; they are never executed or loaded. The separate
``RealHelperBuildTests`` compiles the real helper source into a temporary
build directory and never touches the repository cache or dist.
"""

from __future__ import annotations

import contextlib
import io
import os
import shlex
import shutil
import stat
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coinpaper_wayland import helper_arch, prepare_helper
from coinpaper_wayland.adapters import layer_shell


def _synthetic_elf_header(machine: int, *, magic: bytes = b"\x7fELF") -> bytes:
    """Return a SYNTHETIC ELF64 LE ET_DYN header; never executed/loaded."""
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


def _snapshot(path: Path) -> tuple[object, ...]:
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        return ("symlink", os.readlink(path), info.st_ino, info.st_mode)
    if stat.S_ISREG(info.st_mode):
        return (
            "file",
            path.read_bytes(),
            info.st_ino,
            stat.S_IMODE(info.st_mode),
        )
    if stat.S_ISFIFO(info.st_mode):
        return ("fifo", info.st_ino, stat.S_IMODE(info.st_mode))
    if stat.S_ISDIR(info.st_mode):
        return ("directory", info.st_ino, stat.S_IMODE(info.st_mode))
    return ("other", info.st_ino, info.st_mode)


def _tree_snapshot(directory: Path) -> dict[str, tuple[object, ...]]:
    result: dict[str, tuple[object, ...]] = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory).as_posix()
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            result[relative] = ("symlink", os.readlink(path))
        elif stat.S_ISREG(info.st_mode):
            result[relative] = (
                "file",
                path.read_bytes(),
                stat.S_IMODE(info.st_mode),
            )
        elif stat.S_ISDIR(info.st_mode):
            result[relative] = ("directory", stat.S_IMODE(info.st_mode))
        elif stat.S_ISFIFO(info.st_mode):
            result[relative] = ("fifo", stat.S_IMODE(info.st_mode))
        else:
            result[relative] = ("other", info.st_mode)
    return result


@contextlib.contextmanager
def _temporary_project():
    """Yield (root, project_root, cache_dir) with isolated path globals."""
    with tempfile.TemporaryDirectory(
        prefix="coinpaper-helper-arch-test-"
    ) as temporary:
        root = Path(temporary)
        project = root / "project"
        project.mkdir()
        build_dir = project / ".local" / "coinpaper-wayland"
        with patch.object(
            layer_shell, "PROJECT_ROOT", project
        ), patch.object(layer_shell, "BUILD_DIR", build_dir):
            yield root, project, build_dir


@contextlib.contextmanager
def _synthetic_cache(host_arch: str = "x86_64", *, create_cache: bool = True):
    with _temporary_project() as (_root, project, build_dir):
        if create_cache:
            build_dir.mkdir(parents=True)
        with patch.object(
            layer_shell.helper_arch, "host_arch", return_value=host_arch
        ):
            yield project, build_dir


@contextlib.contextmanager
def _synthetic_toolchain(payload: bytes):
    """Mock a successful compiler that writes a SYNTHETIC payload."""

    def which(name: str) -> str | None:
        return {
            "pkg-config": "/usr/bin/pkg-config",
            "g++": "/usr/bin/g++",
        }.get(name)

    def fake_run(command, **kwargs):
        target = Path(command[command.index("-o") + 1])
        target.write_bytes(payload)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    with patch.dict(
        layer_shell.os.environ, {"CXX": "g++"}, clear=False
    ), patch.object(
        layer_shell.shutil, "which", side_effect=which
    ), patch.object(
        layer_shell.subprocess,
        "check_output",
        return_value="-I/usr/include/qt6",
    ), patch.object(
        layer_shell.subprocess, "run", side_effect=fake_run
    ):
        yield


class HelperPreparationTests(unittest.TestCase):
    def test_adapter_never_compiles_missing_helper(self) -> None:
        with _temporary_project() as (_root, project, _build_dir):
            with patch.object(
                layer_shell.subprocess,
                "run",
                side_effect=AssertionError("compile must not run in adapter"),
            ), patch.object(
                layer_shell.ctypes,
                "CDLL",
                side_effect=AssertionError("must not load missing helper"),
            ):
                with self.assertRaisesRegex(RuntimeError, "not built"):
                    layer_shell._Helper()
            self.assertEqual(list(project.iterdir()), [])

    def test_build_helper_reports_missing_pkg_config(self) -> None:
        with _temporary_project() as (_root, project, _build_dir):
            with patch.object(layer_shell.shutil, "which", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "pkg-config"):
                    layer_shell.build_helper()
            self.assertEqual(list(project.iterdir()), [])

    def test_build_helper_reports_missing_compiler(self) -> None:
        def which(name):
            return "/usr/bin/pkg-config" if name == "pkg-config" else None

        with _temporary_project() as (_root, project, _build_dir):
            with patch.object(
                layer_shell.shutil, "which", side_effect=which
            ), patch.object(
                layer_shell.subprocess,
                "check_output",
                return_value="-I/usr/include/qt6",
            ):
                with self.assertRaisesRegex(RuntimeError, "C\\+\\+ compiler"):
                    layer_shell.build_helper()
            self.assertEqual(list(project.iterdir()), [])

    def test_prepare_helper_cli_check_reports_missing(self) -> None:
        with _temporary_project() as (_root, project, _build_dir):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = prepare_helper.main(["--check"])
            self.assertEqual(code, 1)
            self.assertIn("not built", stderr.getvalue())
            self.assertEqual(list(project.iterdir()), [])


class SyntheticHelperArchitectureTests(unittest.TestCase):
    """SYNTHETIC header/file cases; no real ELF is compiled or loaded here."""

    def test_existing_valid_synthetic_helper_is_reused_without_compile(self) -> None:
        with _synthetic_cache("x86_64") as (_project, build_dir):
            output = layer_shell.helper_path()
            self.assertEqual(output.parent, build_dir)
            output.write_bytes(_synthetic_elf_header(62))
            os.chmod(output, 0o644)
            before = _snapshot(output)
            stdout = io.StringIO()
            with patch.object(
                layer_shell.shutil,
                "which",
                side_effect=AssertionError("must not inspect toolchain"),
            ), patch.object(
                layer_shell.subprocess,
                "check_output",
                side_effect=AssertionError("must not query pkg-config"),
            ), patch.object(
                layer_shell.subprocess,
                "run",
                side_effect=AssertionError("must not compile"),
            ), patch.object(
                layer_shell.ctypes,
                "CDLL",
                side_effect=AssertionError("must not load helper"),
            ), contextlib.redirect_stdout(stdout):
                self.assertEqual(layer_shell.build_helper(), output)
                self.assertEqual(layer_shell.check_helper(), output)
                self.assertEqual(prepare_helper.main(["--check"]), 0)
            self.assertIn(str(output), stdout.getvalue())
            self.assertEqual(_snapshot(output), before)
            self.assertEqual(
                sorted(path.name for path in build_dir.iterdir()),
                [output.name],
            )

    def test_foreign_architecture_is_rejected_in_both_directions(self) -> None:
        cases = (
            ("x86_64", 183, "aarch64", "x86_64"),
            ("aarch64", 62, "x86_64", "aarch64"),
        )
        for host, machine, helper_name, host_name in cases:
            with self.subTest(host=host, helper=helper_name):
                with _synthetic_cache(host) as (_project, build_dir):
                    output = layer_shell.helper_path()
                    output.write_bytes(_synthetic_elf_header(machine))
                    before = _snapshot(output)
                    error_text = io.StringIO()
                    with patch.object(
                        layer_shell.shutil,
                        "which",
                        side_effect=AssertionError("must not use toolchain"),
                    ), patch.object(
                        layer_shell.ctypes,
                        "CDLL",
                        side_effect=AssertionError("must not load helper"),
                    ), contextlib.redirect_stderr(error_text):
                        with self.assertRaisesRegex(
                            RuntimeError,
                            "architecture mismatch",
                        ) as context:
                            layer_shell.build_helper()
                        self.assertIn(helper_name, str(context.exception))
                        self.assertIn(host_name, str(context.exception))
                        with self.assertRaisesRegex(
                            RuntimeError, "architecture mismatch"
                        ):
                            layer_shell.check_helper()
                        with self.assertRaisesRegex(
                            RuntimeError, "architecture mismatch"
                        ):
                            layer_shell._Helper()
                        self.assertEqual(
                            prepare_helper.main(["--check"]), 1
                        )
                    self.assertIn(
                        "architecture mismatch", error_text.getvalue()
                    )
                    self.assertEqual(_snapshot(output), before)
                    self.assertEqual(
                        sorted(path.name for path in build_dir.iterdir()),
                        [output.name],
                    )

    def test_corrupted_or_truncated_existing_header_is_rejected(self) -> None:
        cases = (
            ("truncated", b"\x7fELF"),
            ("bad-magic", _synthetic_elf_header(62, magic=b"NOPE")),
            ("not-elf", b"not an ELF fixture" * 5),
        )
        for label, data in cases:
            with self.subTest(case=label):
                with _synthetic_cache("x86_64") as (_project, build_dir):
                    output = layer_shell.helper_path()
                    output.write_bytes(data)
                    before = _snapshot(output)
                    stderr = io.StringIO()
                    with patch.object(
                        layer_shell.shutil,
                        "which",
                        side_effect=AssertionError("must not use toolchain"),
                    ), patch.object(
                        layer_shell.subprocess,
                        "run",
                        side_effect=AssertionError("must not compile"),
                    ), patch.object(
                        layer_shell.ctypes,
                        "CDLL",
                        side_effect=AssertionError("must not load helper"),
                    ), contextlib.redirect_stderr(stderr):
                        with self.assertRaisesRegex(
                            RuntimeError, "invalid .*header"
                        ):
                            layer_shell.build_helper()
                        with self.assertRaisesRegex(
                            RuntimeError, "invalid .*header"
                        ):
                            layer_shell.check_helper()
                        with self.assertRaisesRegex(
                            RuntimeError, "invalid .*header"
                        ):
                            layer_shell._Helper()
                        self.assertEqual(
                            prepare_helper.main(["--check"]), 1
                        )
                    self.assertIn("header", stderr.getvalue())
                    self.assertEqual(_snapshot(output), before)
                    self.assertEqual(
                        sorted(path.name for path in build_dir.iterdir()),
                        [output.name],
                    )

    def test_valid_symlink_is_rejected_without_replacement(self) -> None:
        with _synthetic_cache("x86_64") as (project, build_dir):
            target = project / "synthetic-reference-helper.so"
            target.write_bytes(_synthetic_elf_header(62))
            output = layer_shell.helper_path()
            output.symlink_to(target)
            output_before = _snapshot(output)
            target_before = _snapshot(target)
            stderr = io.StringIO()
            with patch.object(
                layer_shell.ctypes,
                "CDLL",
                side_effect=AssertionError("must not load helper"),
            ), patch.object(
                layer_shell.shutil,
                "which",
                side_effect=AssertionError("must not use toolchain"),
            ), contextlib.redirect_stderr(stderr):
                with self.assertRaisesRegex(
                    RuntimeError, "symbolic link"
                ):
                    layer_shell.build_helper()
                with self.assertRaisesRegex(
                    RuntimeError, "symbolic link"
                ):
                    layer_shell.check_helper()
                with self.assertRaisesRegex(
                    RuntimeError, "symbolic link"
                ):
                    layer_shell._Helper()
                self.assertEqual(prepare_helper.main(["--check"]), 1)
            self.assertIn("symbolic link", stderr.getvalue())
            self.assertTrue(output.is_symlink())
            self.assertEqual(_snapshot(output), output_before)
            self.assertEqual(_snapshot(target), target_before)
            self.assertEqual(
                sorted(path.name for path in build_dir.iterdir()),
                [output.name],
            )

    def test_broken_symlink_is_rejected_without_replacement(self) -> None:
        with _synthetic_cache("x86_64") as (project, build_dir):
            missing = project / "synthetic-missing-target.so"
            output = layer_shell.helper_path()
            output.symlink_to(missing)
            self.assertTrue(output.is_symlink())
            self.assertFalse(output.exists())
            before = _snapshot(output)
            stderr = io.StringIO()
            with patch.object(
                layer_shell.ctypes,
                "CDLL",
                side_effect=AssertionError("must not load helper"),
            ), patch.object(
                layer_shell.shutil,
                "which",
                side_effect=AssertionError("must not use toolchain"),
            ), contextlib.redirect_stderr(stderr):
                with self.assertRaisesRegex(
                    RuntimeError, "broken symbolic link"
                ):
                    layer_shell.build_helper()
                with self.assertRaisesRegex(
                    RuntimeError, "broken symbolic link"
                ):
                    layer_shell.check_helper()
                with self.assertRaisesRegex(
                    RuntimeError, "broken symbolic link"
                ):
                    layer_shell._Helper()
                self.assertEqual(prepare_helper.main(["--check"]), 1)
            self.assertIn("broken symbolic link", stderr.getvalue())
            self.assertEqual(_snapshot(output), before)
            self.assertTrue(output.is_symlink())
            self.assertFalse(missing.exists())
            self.assertEqual(
                sorted(path.name for path in build_dir.iterdir()),
                [output.name],
            )

    def test_fifo_is_rejected_without_blocking_or_replacement(self) -> None:
        with _synthetic_cache("x86_64") as (_project, build_dir):
            output = layer_shell.helper_path()
            os.mkfifo(output)
            self.assertTrue(stat.S_ISFIFO(os.lstat(output).st_mode))
            before = _snapshot(output)
            stderr = io.StringIO()
            with patch.object(
                layer_shell.ctypes,
                "CDLL",
                side_effect=AssertionError("must not load helper"),
            ), patch.object(
                layer_shell.shutil,
                "which",
                side_effect=AssertionError("must not use toolchain"),
            ), contextlib.redirect_stderr(stderr):
                with self.assertRaisesRegex(
                    RuntimeError, "not a regular file \\(FIFO\\)"
                ):
                    layer_shell.build_helper()
                with self.assertRaisesRegex(
                    RuntimeError, "not a regular file \\(FIFO\\)"
                ):
                    layer_shell.check_helper()
                with self.assertRaisesRegex(
                    RuntimeError, "not a regular file \\(FIFO\\)"
                ):
                    layer_shell._Helper()
                self.assertEqual(prepare_helper.main(["--check"]), 1)
            self.assertIn("FIFO", stderr.getvalue())
            self.assertEqual(_snapshot(output), before)
            self.assertTrue(stat.S_ISFIFO(os.lstat(output).st_mode))
            self.assertEqual(
                sorted(path.name for path in build_dir.iterdir()),
                [output.name],
            )

    def test_directory_or_other_non_regular_object_is_rejected(self) -> None:
        with _synthetic_cache("x86_64") as (_project, build_dir):
            output = layer_shell.helper_path()
            output.mkdir()
            before = _snapshot(output)
            with patch.object(
                layer_shell.shutil,
                "which",
                side_effect=AssertionError("must not use toolchain"),
            ), patch.object(
                layer_shell.ctypes,
                "CDLL",
                side_effect=AssertionError("must not load helper"),
            ):
                with self.assertRaisesRegex(
                    RuntimeError, "not a regular file \\(directory\\)"
                ):
                    layer_shell.build_helper()
                with self.assertRaisesRegex(
                    RuntimeError, "not a regular file \\(directory\\)"
                ):
                    layer_shell.check_helper()
            self.assertEqual(_snapshot(output), before)
            self.assertTrue(output.is_dir())
            self.assertEqual(
                sorted(path.name for path in build_dir.iterdir()),
                [output.name],
            )

    def test_final_cache_directory_symlink_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-helper-arch-test-"
        ) as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            local = project / ".local"
            local.mkdir()
            target = root / "external-cache"
            build_dir = local / "coinpaper-wayland"
            build_dir.symlink_to(target)
            before = _snapshot(build_dir)
            stderr = io.StringIO()
            with patch.object(
                layer_shell, "PROJECT_ROOT", project
            ), patch.object(
                layer_shell, "BUILD_DIR", build_dir
            ), patch.object(
                layer_shell.helper_arch, "host_arch", return_value="x86_64"
            ), patch.object(
                layer_shell.helper_arch,
                "read_helper_arch",
                side_effect=AssertionError("must not read through symlink"),
            ), patch.object(
                layer_shell.subprocess,
                "run",
                side_effect=AssertionError("must not compile"),
            ), patch.object(
                layer_shell.ctypes,
                "CDLL",
                side_effect=AssertionError("must not load helper"),
            ), contextlib.redirect_stderr(stderr):
                with self.assertRaisesRegex(
                    RuntimeError,
                    "build directory.*broken symbolic link",
                ):
                    layer_shell.build_helper()
                with self.assertRaisesRegex(
                    RuntimeError,
                    "build directory.*broken symbolic link",
                ):
                    layer_shell.check_helper()
                self.assertEqual(
                    prepare_helper.main(["--check"]), 1
                )
            self.assertIn("broken symbolic link", stderr.getvalue())
            self.assertEqual(_snapshot(build_dir), before)
            self.assertFalse(target.exists())
            self.assertEqual(
                sorted(path.name for path in local.iterdir()),
                ["coinpaper-wayland"],
            )

    def test_local_symlink_with_valid_external_helper_is_rejected_before_read(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-helper-arch-test-"
        ) as temporary:
            root = Path(temporary)
            project = root / "project"
            other = root / "other"
            project.mkdir()
            other.mkdir()
            external_cache = other / "coinpaper-wayland"
            external_cache.mkdir()
            local_link = project / ".local"
            local_link.symlink_to(other, target_is_directory=True)
            build_dir = local_link / "coinpaper-wayland"
            with patch.object(
                layer_shell, "PROJECT_ROOT", project
            ), patch.object(
                layer_shell, "BUILD_DIR", build_dir
            ), patch.object(
                layer_shell.helper_arch, "host_arch", return_value="x86_64"
            ):
                # SYNTHETIC valid header placed outside project via .local.
                external_helper = external_cache / layer_shell.helper_path().name
                external_helper.write_bytes(_synthetic_elf_header(62))
                other_before = _tree_snapshot(other)
                link_before = _snapshot(local_link)
                helper_before = _snapshot(external_helper)
                stderr = io.StringIO()
                with patch.object(
                    layer_shell.helper_arch,
                    "read_helper_arch",
                    side_effect=AssertionError(
                        "must not read helper behind symlink"
                    ),
                ), patch.object(
                    layer_shell.ctypes,
                    "CDLL",
                    side_effect=AssertionError("must not load helper"),
                ), patch.object(
                    layer_shell.shutil,
                    "which",
                    side_effect=AssertionError("must not use toolchain"),
                ), patch.object(
                    layer_shell.subprocess,
                    "run",
                    side_effect=AssertionError("must not compile"),
                ), contextlib.redirect_stderr(stderr):
                    with self.assertRaisesRegex(
                        RuntimeError, "symbolic link"
                    ):
                        layer_shell.check_helper()
                    with self.assertRaisesRegex(
                        RuntimeError, "symbolic link"
                    ):
                        layer_shell.build_helper()
                    with self.assertRaisesRegex(
                        RuntimeError, "symbolic link"
                    ):
                        layer_shell._Helper()
                    self.assertEqual(
                        prepare_helper.main(["--check"]), 1
                    )
                self.assertIn("symbolic link", stderr.getvalue())
                self.assertEqual(_tree_snapshot(other), other_before)
                self.assertEqual(_snapshot(local_link), link_before)
                self.assertEqual(_snapshot(external_helper), helper_before)
                self.assertTrue(local_link.is_symlink())

    def test_local_symlink_without_nested_cache_creates_nothing(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-helper-arch-test-"
        ) as temporary:
            root = Path(temporary)
            project = root / "project"
            other = root / "other"
            project.mkdir()
            other.mkdir()
            local_link = project / ".local"
            local_link.symlink_to(other, target_is_directory=True)
            build_dir = local_link / "coinpaper-wayland"
            other_before = _tree_snapshot(other)
            link_before = _snapshot(local_link)
            with patch.object(
                layer_shell, "PROJECT_ROOT", project
            ), patch.object(
                layer_shell, "BUILD_DIR", build_dir
            ), patch.object(
                layer_shell.helper_arch, "host_arch", return_value="x86_64"
            ), patch.object(
                layer_shell.helper_arch,
                "read_helper_arch",
                side_effect=AssertionError("must not read helper"),
            ), patch.object(
                layer_shell.ctypes,
                "CDLL",
                side_effect=AssertionError("must not load helper"),
            ), patch.object(
                layer_shell.shutil,
                "which",
                side_effect=AssertionError("must not use toolchain"),
            ), patch.object(
                layer_shell.subprocess,
                "run",
                side_effect=AssertionError("must not compile"),
            ):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    with self.assertRaisesRegex(
                        RuntimeError, "symbolic link"
                    ):
                        layer_shell.check_helper()
                    with self.assertRaisesRegex(
                        RuntimeError, "symbolic link"
                    ):
                        layer_shell.build_helper()
                    with self.assertRaisesRegex(
                        RuntimeError, "symbolic link"
                    ):
                        layer_shell._Helper()
                    self.assertEqual(
                        prepare_helper.main(["--check"]), 1
                    )
                self.assertIn("symbolic link", stderr.getvalue())
            self.assertFalse((other / "coinpaper-wayland").exists())
            self.assertEqual(_tree_snapshot(other), other_before)
            self.assertEqual(_snapshot(local_link), link_before)
            self.assertEqual(
                sorted(path.name for path in project.iterdir()),
                [".local"],
            )
            self.assertEqual(
                sorted(path.name for path in root.iterdir()),
                ["other", "project"],
            )

    def test_broken_local_symlink_is_rejected_without_creation(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-helper-arch-test-"
        ) as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            missing_target = root / "other"
            local_link = project / ".local"
            local_link.symlink_to(missing_target, target_is_directory=True)
            build_dir = local_link / "coinpaper-wayland"
            link_before = _snapshot(local_link)
            with patch.object(
                layer_shell, "PROJECT_ROOT", project
            ), patch.object(
                layer_shell, "BUILD_DIR", build_dir
            ), patch.object(
                layer_shell.helper_arch, "host_arch", return_value="x86_64"
            ), patch.object(
                layer_shell.helper_arch,
                "read_helper_arch",
                side_effect=AssertionError("must not read helper"),
            ), patch.object(
                layer_shell.ctypes,
                "CDLL",
                side_effect=AssertionError("must not load helper"),
            ), patch.object(
                layer_shell.shutil,
                "which",
                side_effect=AssertionError("must not use toolchain"),
            ), patch.object(
                layer_shell.subprocess,
                "run",
                side_effect=AssertionError("must not compile"),
            ):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    with self.assertRaisesRegex(
                        RuntimeError, "broken symbolic link"
                    ):
                        layer_shell.check_helper()
                    with self.assertRaisesRegex(
                        RuntimeError, "broken symbolic link"
                    ):
                        layer_shell.build_helper()
                    with self.assertRaisesRegex(
                        RuntimeError, "broken symbolic link"
                    ):
                        layer_shell._Helper()
                    self.assertEqual(
                        prepare_helper.main(["--check"]), 1
                    )
                self.assertIn("broken symbolic link", stderr.getvalue())
            self.assertEqual(_snapshot(local_link), link_before)
            self.assertFalse(missing_target.exists())
            self.assertEqual(
                sorted(path.name for path in root.iterdir()),
                ["project"],
            )
            self.assertEqual(
                sorted(path.name for path in project.iterdir()),
                [".local"],
            )

    def test_local_fifo_is_rejected_without_creation(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-helper-arch-test-"
        ) as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            local = project / ".local"
            os.mkfifo(local)
            build_dir = local / "coinpaper-wayland"
            before = _snapshot(local)
            stderr = io.StringIO()
            with patch.object(
                layer_shell, "PROJECT_ROOT", project
            ), patch.object(
                layer_shell, "BUILD_DIR", build_dir
            ), patch.object(
                layer_shell.helper_arch, "host_arch", return_value="x86_64"
            ), patch.object(
                layer_shell.subprocess,
                "run",
                side_effect=AssertionError("must not compile"),
            ), patch.object(
                layer_shell.ctypes,
                "CDLL",
                side_effect=AssertionError("must not load helper"),
            ), contextlib.redirect_stderr(stderr):
                with self.assertRaisesRegex(
                    RuntimeError, "build directory.*not a directory \\(FIFO\\)"
                ):
                    layer_shell.build_helper()
                with self.assertRaisesRegex(
                    RuntimeError, "build directory.*not a directory \\(FIFO\\)"
                ):
                    layer_shell.check_helper()
                self.assertEqual(
                    prepare_helper.main(["--check"]), 1
                )
            self.assertIn("FIFO", stderr.getvalue())
            self.assertEqual(_snapshot(local), before)
            self.assertEqual(
                sorted(path.name for path in root.iterdir()),
                ["project"],
            )
            self.assertEqual(
                sorted(path.name for path in project.iterdir()),
                [".local"],
            )

    def test_normal_missing_cache_directory_is_created_inside_project(self) -> None:
        with _synthetic_cache("x86_64", create_cache=False) as (
            project,
            build_dir,
        ):
            output = layer_shell.helper_path()
            with _synthetic_toolchain(_synthetic_elf_header(62)):
                self.assertEqual(layer_shell.build_helper(), output)
            self.assertTrue(output.is_file())
            self.assertTrue((project / ".local").is_dir())
            self.assertFalse((project / ".local").is_symlink())
            self.assertTrue(build_dir.is_dir())
            self.assertFalse(build_dir.is_symlink())
            self.assertEqual(
                sorted(path.name for path in project.iterdir()),
                [".local"],
            )
            self.assertEqual(
                sorted(path.name for path in build_dir.iterdir()),
                [output.name],
            )
            self.assertEqual(layer_shell.check_helper(), output)

    def test_newly_built_temporary_file_is_validated_before_publish(self) -> None:
        cases = (
            (
                "foreign-architecture",
                _synthetic_elf_header(183),
                "architecture mismatch",
            ),
            (
                "corrupted-header",
                b"not-an-elf-temporary",
                "invalid newly built Layer Shell helper header",
            ),
        )
        for label, payload, expected_error in cases:
            with self.subTest(case=label):
                with _synthetic_cache("x86_64") as (_project, build_dir):
                    with _synthetic_toolchain(payload):
                        with self.assertRaisesRegex(
                            RuntimeError, expected_error
                        ):
                            layer_shell.build_helper()
                    self.assertEqual(list(build_dir.iterdir()), [])

    def test_published_synthetic_helper_is_created_from_valid_temp_file(self) -> None:
        with _synthetic_cache("x86_64") as (_project, build_dir):
            output = layer_shell.helper_path()
            with _synthetic_toolchain(_synthetic_elf_header(62)):
                self.assertEqual(layer_shell.build_helper(), output)
            self.assertTrue(output.is_file())
            self.assertEqual(
                output.read_bytes(), _synthetic_elf_header(62)
            )
            self.assertEqual(
                sorted(path.name for path in build_dir.iterdir()),
                [output.name],
            )
            self.assertEqual(layer_shell.check_helper(), output)

    def test_external_symlink_ancestor_of_project_root_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-helper-arch-test-"
        ) as temporary:
            root = Path(temporary)
            real_parent = root / "real"
            project = real_parent / "project"
            project.mkdir(parents=True)
            via_link = root / "via-link"
            via_link.symlink_to(real_parent, target_is_directory=True)
            linked_project = via_link / "project"
            build_dir = linked_project / ".local" / "coinpaper-wayland"
            build_dir.mkdir(parents=True)
            with patch.object(
                layer_shell, "PROJECT_ROOT", linked_project
            ), patch.object(
                layer_shell, "BUILD_DIR", build_dir
            ), patch.object(
                layer_shell.helper_arch, "host_arch", return_value="x86_64"
            ):
                output = layer_shell.helper_path()
                # SYNTHETIC valid header, directory access through external link.
                output.write_bytes(_synthetic_elf_header(62))
                before = _snapshot(output)
                stdout = io.StringIO()
                with patch.object(
                    layer_shell.shutil,
                    "which",
                    side_effect=AssertionError("must not use toolchain"),
                ), patch.object(
                    layer_shell.subprocess,
                    "run",
                    side_effect=AssertionError("must not compile"),
                ), patch.object(
                    layer_shell.ctypes,
                    "CDLL",
                    side_effect=AssertionError("must not load helper"),
                ), contextlib.redirect_stdout(stdout):
                    self.assertEqual(layer_shell.check_helper(), output)
                    self.assertEqual(layer_shell.build_helper(), output)
                    self.assertEqual(prepare_helper.main(["--check"]), 0)
                self.assertIn(str(output), stdout.getvalue())
                self.assertEqual(_snapshot(output), before)
            self.assertTrue(via_link.is_symlink())
            self.assertTrue((project / ".local").is_dir())
            self.assertFalse((project / ".local").is_symlink())


class RealHelperBuildTests(unittest.TestCase):
    """REAL ELF check: compile in a temporary cache, never the repo cache."""

    def test_real_helper_builds_and_passes_architecture_check_in_temp_cache(
        self,
    ) -> None:
        compiler = shlex.split(os.environ.get("CXX", "g++"))[0]
        if shutil.which("pkg-config") is None or shutil.which(compiler) is None:
            self.skipTest("pkg-config or C++ compiler is unavailable")
        probe = subprocess.run(
            ["pkg-config", "--exists", "Qt6Gui", "Qt6Core"],
            capture_output=True,
            text=True,
        )
        if probe.returncode != 0:
            self.skipTest("Qt6 development files are unavailable")
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-helper-real-test-"
        ) as temporary, patch.object(
            layer_shell, "PROJECT_ROOT", Path(temporary) / "project"
        ), patch.object(
            layer_shell,
            "BUILD_DIR",
            Path(temporary) / "project" / ".local" / "coinpaper-wayland",
        ):
            project = Path(temporary) / "project"
            project.mkdir()
            built = layer_shell.build_helper()
            self.assertTrue(built.is_file())
            self.assertFalse(built.is_symlink())
            self.assertEqual(built.parent, layer_shell.BUILD_DIR)
            self.assertTrue((project / ".local").is_dir())
            self.assertFalse((project / ".local").is_symlink())
            self.assertEqual(
                helper_arch.read_helper_arch(built),
                helper_arch.host_arch(),
            )
            self.assertEqual(layer_shell.check_helper(), built)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(prepare_helper.main(["--check"]), 0)
            self.assertIn(str(built), stdout.getvalue())
            self.assertEqual(
                sorted(path.name for path in layer_shell.BUILD_DIR.iterdir()),
                [built.name],
            )
            self.assertEqual(
                sorted(path.name for path in project.iterdir()),
                [".local"],
            )


if __name__ == "__main__":
    unittest.main()
