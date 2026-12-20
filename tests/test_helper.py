"""Unit tests for explicit Layer Shell helper preparation."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coinpaper_wayland import prepare_helper
from coinpaper_wayland.adapters import layer_shell


class HelperPreparationTests(unittest.TestCase):
    def test_adapter_never_compiles_missing_helper(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            layer_shell, "BUILD_DIR", Path(temporary)
        ), patch.object(
            layer_shell.subprocess,
            "run",
            side_effect=AssertionError("compile must not run in adapter"),
        ):
            with self.assertRaisesRegex(RuntimeError, "not built"):
                layer_shell._Helper()
            self.assertEqual(list(Path(temporary).iterdir()), [])

    def test_build_helper_reports_missing_pkg_config(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            layer_shell, "BUILD_DIR", Path(temporary)
        ), patch.object(layer_shell.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "pkg-config"):
                layer_shell.build_helper()

    def test_build_helper_reports_missing_compiler(self) -> None:
        def which(name):
            return "/usr/bin/pkg-config" if name == "pkg-config" else None

        with tempfile.TemporaryDirectory() as temporary, patch.object(
            layer_shell, "BUILD_DIR", Path(temporary)
        ), patch.object(
            layer_shell.shutil, "which", side_effect=which
        ), patch.object(
            layer_shell.subprocess,
            "check_output",
            return_value="-I/usr/include/qt6",
        ):
            with self.assertRaisesRegex(RuntimeError, "C\\+\\+ compiler"):
                layer_shell.build_helper()

    def test_prepare_helper_cli_check_reports_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            layer_shell, "BUILD_DIR", Path(temporary)
        ):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = prepare_helper.main(["--check"])
            self.assertEqual(code, 1)
            self.assertIn("not built", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
