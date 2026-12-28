"""Regression tests for W6.5 live kits, manifests and Core provenance."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from coinpaper_wayland import live_check as live
from coinpaper_wayland import live_kit
from coinpaper_wayland.core import CORE_COMMIT, CORE_TAG, W3_CORE_COMMIT, W3_CORE_TAG

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
BUILDER = PROJECT_ROOT / "tools" / "build-w6.5-kits.py"
CHECKER = PROJECT_ROOT / "tools" / "check-w6.5-kits.py"


def extract_archive(archive: Path, destination: Path) -> Path:
    with zipfile.ZipFile(archive) as bundle:
        roots = set()
        for info in bundle.infolist():
            if info.is_dir():
                continue
            name = info.filename
            root = name.split("/", 1)[0]
            roots.add(root)
            relative = name.split("/", 1)[1]
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bundle.read(info))
            mode_bits = info.external_attr >> 16
            os.chmod(target, 0o755 if mode_bits & 0o111 else 0o644)
    if len(roots) != 1:
        raise AssertionError(f"unexpected archive roots: {roots}")
    return destination


class LiveKitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CORE_REPO.is_dir():
            raise unittest.SkipTest("Coinpaper Core repository is unavailable")
        cls._temporary = tempfile.TemporaryDirectory(
            prefix="coinpaper-live-kit-test-"
        )
        cls.output = Path(cls._temporary.name) / "dist"
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(BUILDER),
                "--core-repo",
                str(CORE_REPO),
                "--output-dir",
                str(cls.output),
            ],
            cwd=PROJECT_ROOT,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"W6.5 builder failed: {result.stdout}\n{result.stderr}"
            )
        cls.hyprland = cls.output / "coinpaper-wayland-w6.5-hyprland-kit.zip"
        cls.niri = cls.output / "coinpaper-wayland-w6.5-niri-kit.zip"
        cls.checksum = cls.output / "coinpaper-wayland-w6.5-kits.sha256"

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def test_w65_archives_pass_manifest_core_checksum_and_git_checks(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(CHECKER),
                "--core-repo",
                str(CORE_REPO),
                "--output-dir",
                str(self.output),
            ],
            cwd=PROJECT_ROOT,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            msg=f"{result.stdout}\n{result.stderr}",
        )
        self.assertIn("W6.5 LIVE KITS VERIFIED", result.stdout)
        self.assertIn("Core Git objects verified", result.stdout)
        for archive, target in (
            (self.hyprland, "hyprland"),
            (self.niri, "niri"),
        ):
            details = live_kit.verify_archive(
                archive,
                live_kit.W65_KIT_PROFILE,
                expected_sha256=live_kit.sha256_file(archive),
                target=target,
                core_repo=CORE_REPO,
                core_repo_lock_path=PROJECT_ROOT / "core.lock",
            )
            self.assertEqual(details["kit"]["kit_version"], "w6.5-live-1")
            self.assertEqual(details["kit"]["core"]["tag"], CORE_TAG)
            self.assertEqual(details["kit"]["core"]["commit"], CORE_COMMIT)
            self.assertEqual(
                (details["core"]["tag"], details["core"]["commit"]),
                (CORE_TAG, CORE_COMMIT),
            )
            self.assertEqual(len(details["core"]["files"]), 27)
            self.assertIsNotNone(details["manifest"])
            self.assertIn(
                "coinpaper_wayland/live_check.py",
                {entry["path"] for entry in details["manifest"]["files"]},
            )
        self.assertIn("coinpaper-wayland-w6.5-hyprland-kit.zip", self.checksum.read_text())
        self.assertIn("coinpaper-wayland-w6.5-niri-kit.zip", self.checksum.read_text())

    def test_w65_build_is_reproducible_without_w3_archives(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-live-kit-rebuild-"
        ) as temporary:
            output = Path(temporary) / "dist"
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(BUILDER),
                    "--core-repo",
                    str(CORE_REPO),
                    "--output-dir",
                    str(output),
                ],
                cwd=PROJECT_ROOT,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                result.returncode,
                0,
                msg=f"{result.stdout}\n{result.stderr}",
            )
            for name in (
                "coinpaper-wayland-w6.5-hyprland-kit.zip",
                "coinpaper-wayland-w6.5-niri-kit.zip",
                "coinpaper-wayland-w6.5-kits.sha256",
            ):
                self.assertEqual(
                    live_kit.sha256_file(output / name),
                    live_kit.sha256_file(self.output / name),
                    msg=name,
                )
            self.assertEqual(
                sorted(path.name for path in output.iterdir()),
                [
                    "coinpaper-wayland-w6.5-hyprland-kit.zip",
                    "coinpaper-wayland-w6.5-kits.sha256",
                    "coinpaper-wayland-w6.5-niri-kit.zip",
                ],
            )

    def test_w65_tampering_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-live-kit-tamper-"
        ) as temporary:
            baseline = extract_archive(
                self.hyprland,
                Path(temporary) / "baseline",
            )
            cases = []

            def mutate_core(root: Path) -> None:
                target = root / "core" / "Sky.js"
                target.write_bytes(target.read_bytes() + b"\n// tampered\n")

            cases.append(("core-file", mutate_core))

            def mutate_package(root: Path) -> None:
                target = root / "coinpaper_wayland" / "live_check.py"
                target.write_bytes(target.read_bytes() + b"\n# tampered\n")

            cases.append(("package-file", mutate_package))

            def extra_file(root: Path) -> None:
                (root / "unexpected.txt").write_text("x\n", encoding="utf-8")

            cases.append(("extra-file", extra_file))

            def wrong_version(root: Path) -> None:
                path = root / "kit.json"
                document = json.loads(path.read_text(encoding="utf-8"))
                document["kit_version"] = "w3-live-4"
                path.write_text(json.dumps(document) + "\n", encoding="utf-8")

            cases.append(("wrong-version", wrong_version))

            def tamper_manifest(root: Path) -> None:
                path = root / "manifest.json"
                document = json.loads(path.read_text(encoding="utf-8"))
                document["files"][0]["sha256"] = "0" * 64
                path.write_text(json.dumps(document) + "\n", encoding="utf-8")

            cases.append(("manifest-hash", tamper_manifest))

            def symlink_entry(root: Path) -> None:
                os.symlink(
                    root / "README.md",
                    root / "README-link.md",
                )

            cases.append(("symlink", symlink_entry))

            for label, mutate in cases:
                with self.subTest(case=label):
                    copy = Path(temporary) / f"case-{label}"
                    shutil.copytree(baseline, copy)
                    mutate(copy)
                    with self.assertRaises(live_kit.LiveKitError):
                        live_kit.verify_live_kit_tree(
                            copy,
                            live_kit.W65_KIT_PROFILE,
                            target="hyprland",
                        )

    def test_runtime_profile_checks_manifest_and_kit_version(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-live-kit-runtime-"
        ) as temporary:
            extracted = extract_archive(
                self.hyprland,
                Path(temporary) / "kit",
            )
            with patch.object(live, "_kit_root", return_value=extracted):
                profile = live._resolve_kit_profile(None, "hyprland")
                self.assertEqual(profile.name, "w6.5-live-1")
                manifest, _ = live._verify_core_manifest(
                    extracted / "core",
                    profile=profile,
                    lock_path=extracted / "core.lock",
                )
                self.assertEqual(manifest["tag"], CORE_TAG)
                self.assertEqual(manifest["commit"], CORE_COMMIT)
            # Runtime accepts generated .local/ and results/ directories.
            (extracted / ".local" / "coinpaper-wayland").mkdir(parents=True)
            (extracted / "results").mkdir()
            with patch.object(live, "_kit_root", return_value=extracted):
                profile = live._resolve_kit_profile("w6.5-live-1", "hyprland")
                self.assertEqual(profile.name, "w6.5-live-1")
            with patch.object(live, "_kit_root", return_value=extracted):
                with self.assertRaises(live.LiveFailure):
                    live._resolve_kit_profile("w6.5-live-1", "niri")

    def test_w3_builder_still_builds_core_010_in_isolation(self) -> None:
        old_hashes = {}
        for name in (
            "coinpaper-wayland-w3-hyprland-kit.zip",
            "coinpaper-wayland-w3-niri-kit.zip",
            "coinpaper-wayland-w3-kits.sha256",
        ):
            old = PROJECT_ROOT / "dist" / name
            old_hashes[name] = (
                live_kit.sha256_file(old) if old.is_file() else None
            )
        spec = importlib.util.spec_from_file_location(
            "coinpaper_build_w3_kits_test",
            PROJECT_ROOT / "tools" / "build-w3-kits.py",
        )
        self.assertIsNotNone(spec)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-w3-kit-test-"
        ) as temporary:
            output = Path(temporary) / "dist"
            module.DIST_DIR = output
            module.CORE_REPO = CORE_REPO
            with redirect_stdout(StringIO()):
                self.assertEqual(module.main(), 0)
            for target in ("hyprland", "niri"):
                archive = output / f"coinpaper-wayland-w3-{target}-kit.zip"
                details = live_kit.verify_archive(
                    archive,
                    live_kit.W3_KIT_PROFILE,
                    expected_sha256=live_kit.sha256_file(archive),
                    target=target,
                    core_repo=CORE_REPO,
                )
                self.assertEqual(details["kit"]["kit_version"], "w3-live-4")
                self.assertEqual(
                    (details["kit"]["core"]["tag"], details["kit"]["core"]["commit"]),
                    (W3_CORE_TAG, W3_CORE_COMMIT),
                )
                self.assertEqual(details["core"]["tag"], W3_CORE_TAG)
                self.assertEqual(len(details["core"]["files"]), 27)
        for name, old_hash in old_hashes.items():
            old = PROJECT_ROOT / "dist" / name
            if old_hash is not None:
                self.assertEqual(live_kit.sha256_file(old), old_hash)


if __name__ == "__main__":
    unittest.main()
