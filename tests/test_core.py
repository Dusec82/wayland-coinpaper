"""Core pin, core.lock provenance and runtime composition tests."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from coinpaper_wayland.core import (
    CORE_COMMIT,
    CORE_LOCK_PATH,
    CORE_TAG,
    LICENSE_AND_ATTRIBUTION_PATHS,
    W3_CORE_COMMIT,
    W3_CORE_TAG,
    CoreExportError,
    export_core,
    load_core_lock,
    verify_selected_bundled_core,
    verify_exported_runtime,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"


class CorePinTests(unittest.TestCase):
    def test_current_core_pin(self) -> None:
        self.assertEqual(CORE_TAG, "v0.1.2")
        self.assertEqual(
            CORE_COMMIT, "af48175f0d02fae0867d53dc2e4ab3c4b021fa3d"
        )

    def test_w3_kits_stay_on_qualified_core(self) -> None:
        self.assertEqual(W3_CORE_TAG, "v0.1.0")
        self.assertEqual(
            W3_CORE_COMMIT, "923214f2616c45e850d37b888d596a8f38abae88"
        )

    def test_core_lock_pins_tag_commit_files_and_licenses(self) -> None:
        self.assertEqual(CORE_LOCK_PATH, PROJECT_ROOT / "core.lock")
        lock = load_core_lock()
        self.assertEqual((lock.tag, lock.commit), (CORE_TAG, CORE_COMMIT))
        self.assertEqual(len(lock.files), 27)
        self.assertEqual(len({spec.path for spec in lock.files}), 27)
        self.assertIn("LICENSE", lock.licenses)
        self.assertIn("ORIGIN.md", lock.licenses)
        self.assertIn("data/NOTICE.md", lock.licenses)
        self.assertIn("data/SunCalc-LICENSE.txt", lock.licenses)
        self.assertTrue(
            set(LICENSE_AND_ATTRIBUTION_PATHS).issubset(set(lock.licenses))
        )


class CoreExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CORE_REPO.is_dir():
            raise unittest.SkipTest("Coinpaper Core repository is unavailable")
        cls._temporary = tempfile.TemporaryDirectory(
            prefix="coinpaper-core-lock-test-"
        )
        cls.root = Path(cls._temporary.name)
        cls.lock = load_core_lock()
        cls.export_dir = export_core(CORE_REPO, cls.root / "baseline")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def copy_export(self, name: str) -> Path:
        target = self.root / name
        shutil.copytree(self.export_dir, target, symlinks=True)
        return target

    def write_lock(self, name: str, document: dict) -> Path:
        path = self.root / name
        path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    def lock_document(self) -> dict:
        return json.loads(CORE_LOCK_PATH.read_text(encoding="utf-8"))

    def test_exported_runtime_matches_lock_and_licenses(self) -> None:
        verify_exported_runtime(self.export_dir, self.lock)
        actual = {
            path.relative_to(self.export_dir).as_posix()
            for path in self.export_dir.rglob("*")
            if path.is_file()
        }
        self.assertEqual(actual, {spec.path for spec in self.lock.files})
        for spec in self.lock.files:
            path = self.export_dir / spec.path
            self.assertFalse(path.is_symlink(), spec.path)
            data = path.read_bytes()
            self.assertEqual(len(data), spec.size, spec.path)
            self.assertEqual(
                hashlib.sha256(data).hexdigest(), spec.sha256, spec.path
            )
            expected_mode = 0o755 if spec.mode == "100755" else 0o644
            self.assertEqual(path.stat().st_mode & 0o777, expected_mode)
        self.assertIn(b"MIT License", (self.export_dir / "LICENSE").read_bytes())
        self.assertIn(b"SunCalc", (self.export_dir / "ORIGIN.md").read_bytes())
        self.assertIn(
            b"Creative Commons Attribution 4.0",
            (self.export_dir / "data" / "NOTICE.md").read_bytes(),
        )
        self.assertIn(
            b"Redistribution and use",
            (self.export_dir / "data" / "SunCalc-LICENSE.txt").read_bytes(),
        )
        runtime_text = subprocess.check_output(
            ["git", "-C", str(CORE_REPO), "show", f"{CORE_TAG}:runtime.txt"],
            text=True,
        )
        self.assertEqual(
            tuple(runtime_text.splitlines()),
            tuple(spec.path for spec in self.lock.files),
        )

    def test_detects_substituted_runtime_and_license_content(self) -> None:
        copy = self.copy_export("modified-runtime")
        stage = copy / "Stage.qml"
        stage.write_bytes(stage.read_bytes() + b"\n// tampered\n")
        with self.assertRaisesRegex(CoreExportError, "Stage.qml"):
            verify_exported_runtime(copy, self.lock)
        for index, name in enumerate(
            ("LICENSE", "data/SunCalc-LICENSE.txt")
        ):
            with self.subTest(name=name):
                copy = self.copy_export(f"modified-license-{index}")
                target = copy / name
                target.write_bytes(target.read_bytes() + b"\n")
                with self.assertRaises(CoreExportError):
                    verify_exported_runtime(copy, self.lock)

    def test_detects_missing_runtime_and_license_files(self) -> None:
        for index, name in enumerate(
            ("scripts/quotes.py", "data/NOTICE.md")
        ):
            with self.subTest(name=name):
                copy = self.copy_export(f"missing-{index}")
                (copy / name).unlink()
                with self.assertRaisesRegex(CoreExportError, "missing files"):
                    verify_exported_runtime(copy, self.lock)

    def test_detects_extra_file_and_directory(self) -> None:
        copy = self.copy_export("extra-file")
        (copy / "extra.txt").write_text("unexpected\n", encoding="utf-8")
        with self.assertRaisesRegex(CoreExportError, "unexpected file"):
            verify_exported_runtime(copy, self.lock)
        copy = self.copy_export("extra-directory")
        (copy / "extra-dir").mkdir()
        with self.assertRaisesRegex(CoreExportError, "unexpected directory"):
            verify_exported_runtime(copy, self.lock)

    def test_rejects_symlink_instead_of_runtime_file(self) -> None:
        copy = self.copy_export("symlink-file")
        stage = copy / "Stage.qml"
        outside = self.root / "outside-stage.qml"
        outside.write_bytes(stage.read_bytes())
        stage.unlink()
        os.symlink(outside, stage)
        with self.assertRaisesRegex(CoreExportError, "symbolic link"):
            verify_exported_runtime(copy, self.lock)

    def test_rejects_symlinked_runtime_directory(self) -> None:
        copy = self.copy_export("symlink-directory")
        moved = self.root / "outside-data"
        os.rename(copy / "data", moved)
        os.symlink(moved, copy / "data", target_is_directory=True)
        with self.assertRaisesRegex(CoreExportError, "symbolic link"):
            verify_exported_runtime(copy, self.lock)

    def test_verify_rejects_symlinked_parent_and_does_not_create_dirs(
        self,
    ) -> None:
        real_parent = self.root / "verify-real-parent"
        real_parent.mkdir()
        real_core = real_parent / "core"
        shutil.copytree(self.export_dir, real_core, symlinks=True)
        alias = self.root / "verify-alias"
        os.symlink(real_parent, alias, target_is_directory=True)
        with self.assertRaisesRegex(CoreExportError, "symbolic link"):
            verify_exported_runtime(alias / "core", self.lock)
        verify_exported_runtime(real_core, self.lock)

        missing_parent = self.root / "verify-missing-parent"
        missing_core = missing_parent / "core"
        with self.assertRaisesRegex(CoreExportError, "not found"):
            verify_exported_runtime(missing_core, self.lock)
        self.assertFalse(missing_parent.exists())

    def test_verify_rejects_dotdot_before_path_normalization(self) -> None:
        workdir = self.root / "verify-dotdot"
        workdir.mkdir()
        lexical_core = workdir / "core"
        shutil.copytree(self.export_dir, lexical_core, symlinks=True)
        other_sub = workdir / "other" / "sub"
        other_sub.mkdir(parents=True)
        alias = workdir / "alias"
        os.symlink(other_sub, alias, target_is_directory=True)
        with self.assertRaisesRegex(CoreExportError, r"\.\."):
            verify_exported_runtime(alias / ".." / "core", self.lock)
        self.assertTrue(alias.is_symlink())
        self.assertFalse((workdir / "other" / "core").exists())
        verify_exported_runtime(lexical_core, self.lock)

    def test_verify_selected_bundled_core_rejects_dotdot(self) -> None:
        root = self.root / "selected-bundled-dotdot"
        root.mkdir()
        shutil.copytree(
            self.export_dir, root / "core", symlinks=True
        )
        (root / "install.json").write_text("{}\n", encoding="utf-8")
        shutil.copy2(CORE_LOCK_PATH, root / "core.lock")
        other_sub = root / "other" / "sub"
        other_sub.mkdir(parents=True)
        alias = root / "alias"
        os.symlink(other_sub, alias, target_is_directory=True)
        with self.assertRaisesRegex(CoreExportError, r"\.\."):
            verify_selected_bundled_core(alias / ".." / "core", root)
        self.assertFalse((root / "other" / "core").exists())
        self.assertEqual(
            verify_selected_bundled_core(root / "core", root),
            root / "core",
        )

    def test_export_rejects_dotdot_without_side_effects(self) -> None:
        workdir = self.root / "export-dotdot"
        other_sub = workdir / "other" / "sub"
        other_sub.mkdir(parents=True)
        alias = workdir / "alias"
        os.symlink(other_sub, alias, target_is_directory=True)
        with self.assertRaisesRegex(CoreExportError, r"\.\."):
            export_core(CORE_REPO, alias / ".." / "core")
        self.assertTrue(alias.is_symlink())
        self.assertEqual(list(other_sub.iterdir()), [])
        self.assertFalse((workdir / "other" / "core").exists())
        self.assertFalse((workdir / "core").exists())

        missing = workdir / "missing"
        with self.assertRaisesRegex(CoreExportError, r"\.\."):
            export_core(CORE_REPO, missing / ".." / "core")
        self.assertFalse(missing.exists())
        self.assertFalse((workdir / "core").exists())

    def test_export_rejects_unsafe_destinations(self) -> None:
        real = self.root / "real-target"
        real.mkdir()
        dest_link = self.root / "dest-link"
        os.symlink(real, dest_link, target_is_directory=True)
        with self.assertRaisesRegex(CoreExportError, "symbolic link"):
            export_core(CORE_REPO, dest_link)
        self.assertEqual(list(real.iterdir()), [])

        nonempty = self.root / "nonempty"
        nonempty.mkdir()
        sentinel = nonempty / "keep.txt"
        sentinel.write_text("keep\n", encoding="utf-8")
        with self.assertRaisesRegex(CoreExportError, "must be empty"):
            export_core(CORE_REPO, nonempty)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep\n")
        self.assertEqual([path.name for path in nonempty.iterdir()], ["keep.txt"])

        parent = self.root / "parent-real"
        parent.mkdir()
        parent_link = self.root / "parent-link"
        os.symlink(parent, parent_link, target_is_directory=True)
        with self.assertRaisesRegex(CoreExportError, "symbolic link"):
            export_core(CORE_REPO, parent_link / "core")
        self.assertEqual(list(parent.iterdir()), [])

    def test_w3_v010_export_remains_compatible(self) -> None:
        destination = export_core(
            CORE_REPO,
            self.root / "w3-core",
            tag=W3_CORE_TAG,
            commit=W3_CORE_COMMIT,
        )
        files = [
            path.relative_to(destination).as_posix()
            for path in destination.rglob("*")
            if path.is_file()
        ]
        self.assertEqual(len(files), len(self.lock.files))
        for name in LICENSE_AND_ATTRIBUTION_PATHS:
            path = destination / name
            self.assertTrue(path.is_file(), name)
            self.assertFalse(path.is_symlink(), name)
        with self.assertRaisesRegex(CoreExportError, "not pinned"):
            export_core(
                CORE_REPO,
                self.root / "bad-w3",
                tag=W3_CORE_TAG,
                commit=CORE_COMMIT,
            )

    def test_lock_rejects_tampered_content_and_mode(self) -> None:
        document = self.lock_document()
        document["files"][0]["sha256"] = "0" * 64
        lock_path = self.write_lock("bad-hash.lock", document)
        with self.assertRaisesRegex(CoreExportError, "content differs"):
            export_core(
                CORE_REPO,
                self.root / "bad-hash-export",
                lock_path=lock_path,
            )

        document = self.lock_document()
        for entry in document["files"]:
            if entry["path"] == "build.sh":
                entry["mode"] = "100644"
        lock_path = self.write_lock("bad-mode.lock", document)
        with self.assertRaisesRegex(CoreExportError, "mode differs"):
            export_core(
                CORE_REPO,
                self.root / "bad-mode-export",
                lock_path=lock_path,
            )

    def test_lock_rejects_runtime_list_mismatch(self) -> None:
        document = self.lock_document()
        document["files"] = [
            entry for entry in document["files"] if entry["path"] != "Draft.js"
        ]
        lock_path = self.write_lock("missing-entry.lock", document)
        with self.assertRaisesRegex(CoreExportError, "unexpected in runtime.txt"):
            export_core(
                CORE_REPO,
                self.root / "missing-entry-export",
                lock_path=lock_path,
            )

        document = self.lock_document()
        document["files"].append(
            {
                "path": "Extra.qml",
                "mode": "100644",
                "size": 0,
                "sha256": "0" * 64,
            }
        )
        lock_path = self.write_lock("extra-entry.lock", document)
        with self.assertRaisesRegex(CoreExportError, "missing in runtime.txt"):
            export_core(
                CORE_REPO,
                self.root / "extra-entry-export",
                lock_path=lock_path,
            )

    def test_lock_rejects_wrong_tag_resolution(self) -> None:
        document = self.lock_document()
        document["commit"] = W3_CORE_COMMIT
        lock_path = self.write_lock("wrong-commit.lock", document)
        with self.assertRaisesRegex(CoreExportError, "resolves to"):
            export_core(
                CORE_REPO,
                self.root / "wrong-commit-export",
                tag="v0.1.2",
                commit=W3_CORE_COMMIT,
                lock_path=lock_path,
            )

    def test_lock_rejects_invalid_metadata_and_license_entries(self) -> None:
        for name in LICENSE_AND_ATTRIBUTION_PATHS:
            with self.subTest(missing_license=name):
                document = self.lock_document()
                document["licenses"] = [
                    entry for entry in document["licenses"] if entry != name
                ]
                lock_path = self.write_lock(
                    f"missing-license-{name.replace('/', '-')}.lock",
                    document,
                )
                with self.assertRaisesRegex(CoreExportError, "missing license"):
                    load_core_lock(lock_path)

        document = self.lock_document()
        document["files"] = [
            entry for entry in document["files"] if entry["path"] != "LICENSE"
        ]
        lock_path = self.write_lock("license-not-in-files.lock", document)
        with self.assertRaisesRegex(CoreExportError, "absent from files"):
            load_core_lock(lock_path)

        document = self.lock_document()
        document["files"][0]["path"] = "../Aurora.qml"
        lock_path = self.write_lock("unsafe-path.lock", document)
        with self.assertRaisesRegex(CoreExportError, "unsafe runtime path"):
            load_core_lock(lock_path)

        document = self.lock_document()
        document["files"].append(document["files"][0])
        lock_path = self.write_lock("duplicate-file.lock", document)
        with self.assertRaisesRegex(CoreExportError, "duplicate"):
            load_core_lock(lock_path)

        link = self.root / "lock-link"
        os.symlink(CORE_LOCK_PATH, link)
        with self.assertRaisesRegex(CoreExportError, "symbolic link"):
            load_core_lock(link)

    def test_check_core_cli_passes_in_isolation(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "coinpaper_wayland.check_core",
                "--core-repo",
                str(CORE_REPO),
            ],
            cwd=PROJECT_ROOT,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("CORE CHECK PASSED", result.stdout)

    def test_check_core_cli_runs_without_site_packages_or_qt(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-S",
                "-m",
                "coinpaper_wayland.check_core",
                "--core-repo",
                str(CORE_REPO),
            ],
            cwd=PROJECT_ROOT,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("CORE CHECK PASSED", result.stdout)


class SyntheticCoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._temporary = tempfile.TemporaryDirectory(
            prefix="coinpaper-core-synthetic-"
        )
        cls.root = Path(cls._temporary.name)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def git(
        self,
        repo: Path,
        *args: str,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update(
            {
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_NAME": "Core Test",
                "GIT_AUTHOR_EMAIL": "core-test@example.invalid",
                "GIT_COMMITTER_NAME": "Core Test",
                "GIT_COMMITTER_EMAIL": "core-test@example.invalid",
            }
        )
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            check=check,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )

    def init_repo(self, name: str) -> Path:
        repo = self.root / name
        repo.mkdir()
        result = subprocess.run(
            ["git", "init", "-q", str(repo)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={
                **os.environ,
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
            },
        )
        self.assertEqual(result.returncode, 0)
        return repo

    def commit_tag(
        self,
        repo: Path,
        paths: list[str],
        tag: str,
        *,
        annotated: bool = True,
    ) -> str:
        (repo / "runtime.txt").write_text(
            "\n".join(paths) + "\n", encoding="utf-8"
        )
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "fixture")
        if annotated:
            self.git(repo, "tag", "-a", tag, "-m", tag)
        else:
            self.git(repo, "tag", tag)
        return self.git(repo, "rev-parse", "HEAD").stdout.strip()

    def write_fake_lock(
        self,
        name: str,
        tag: str,
        commit: str,
        entries: list[dict],
    ) -> Path:
        document = {
            "schema": 1,
            "tag": tag,
            "commit": commit,
            "licenses": list(LICENSE_AND_ATTRIBUTION_PATHS),
            "files": entries,
        }
        path = self.root / name
        path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    def regular_entries(self, files: dict[str, bytes]) -> list[dict]:
        return [
            {
                "path": name,
                "mode": "100644",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            for name, data in files.items()
        ]

    def base_files(self) -> dict[str, bytes]:
        return {
            "LICENSE": b"MIT License\n",
            "ORIGIN.md": b"Origin\n",
            "data/NOTICE.md": b"Notice\n",
            "data/SunCalc-LICENSE.txt": b"BSD\n",
            "Scene.qml": b"Item {}\n",
        }

    def test_export_uses_verified_git_objects_not_worktree(self) -> None:
        repo = self.init_repo("positive")
        files = self.base_files()
        for name, data in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        paths = list(files)
        tag = "v9.9.9"
        commit = self.commit_tag(repo, paths, tag)
        lock_path = self.write_fake_lock(
            "positive.lock", tag, commit, self.regular_entries(files)
        )
        (repo / "LICENSE").write_bytes(b"tampered working tree\n")
        destination = export_core(
            repo,
            self.root / "positive-out",
            tag=tag,
            commit=commit,
            lock_path=lock_path,
        )
        lock = load_core_lock(lock_path)
        verify_exported_runtime(destination, lock)
        self.assertEqual((destination / "LICENSE").read_bytes(), b"MIT License\n")
        self.assertEqual(
            sorted(
                path.relative_to(destination).as_posix()
                for path in destination.rglob("*")
                if path.is_file()
            ),
            sorted(paths),
        )

    def test_lightweight_tag_is_rejected(self) -> None:
        repo = self.init_repo("lightweight")
        files = self.base_files()
        for name, data in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        tag = "v9.9.8"
        commit = self.commit_tag(repo, list(files), tag, annotated=False)
        lock_path = self.write_fake_lock(
            "lightweight.lock", tag, commit, self.regular_entries(files)
        )
        with self.assertRaisesRegex(CoreExportError, "annotated tag"):
            export_core(
                repo,
                self.root / "lightweight-out",
                tag=tag,
                commit=commit,
                lock_path=lock_path,
            )

    def test_symlink_in_git_tree_is_rejected(self) -> None:
        repo = self.init_repo("git-symlink")
        files = self.base_files()
        for name, data in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        os.symlink("LICENSE", repo / "Bad.qml")
        paths = list(files) + ["Bad.qml"]
        tag = "v9.9.7"
        commit = self.commit_tag(repo, paths, tag)
        entries = self.regular_entries(files)
        entries.append(
            {
                "path": "Bad.qml",
                "mode": "100644",
                "size": len(b"LICENSE"),
                "sha256": hashlib.sha256(b"LICENSE").hexdigest(),
            }
        )
        lock_path = self.write_fake_lock(
            "git-symlink.lock", tag, commit, entries
        )
        with self.assertRaisesRegex(CoreExportError, "not a regular file"):
            export_core(
                repo,
                self.root / "git-symlink-out",
                tag=tag,
                commit=commit,
                lock_path=lock_path,
            )


if __name__ == "__main__":
    unittest.main()
