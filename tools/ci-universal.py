"""Exercise the unpacked test kit on a disposable native runner."""

import ctypes
import hashlib
import json
import os
import platform
from pathlib import Path
import shlex
import subprocess
import tempfile
import time

import PySide6
from PySide6 import QtCore, QtGui, QtQml, QtQuick, QtWidgets  # noqa: F401


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reject_corruption(other, args, home):
    """Corrupt only a private copy of the kit on a disposable runner."""
    before = snapshot(home)
    original = other.read_bytes()
    try:
        other.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        result = subprocess.run(
            ["./install.sh", *args], capture_output=True, text=True, timeout=30
        )
        assert result.returncode == 1 and other.name in result.stderr, result.stderr
        after = snapshot(home)
        changed = [p for p in before.keys() | after.keys() if before.get(p) != after.get(p)]
        assert not changed, f"failed preflight changed the profile: {changed}"
    finally:
        other.write_bytes(original)
    print("Rejected corrupt unused helper", args, flush=True)


def snapshot(home):
    return {
        p: (p.lstat().st_mode, p.readlink() if p.is_symlink()
            else digest(p) if p.is_file() else None)
        for p in home.rglob("*")
    }


def exercise_layer(launcher):
    """Require a configure handshake on the CI-only headless compositor."""
    assert os.environ["WAYLAND_DISPLAY"].startswith("wayland-")
    assert "LD_LIBRARY_PATH" not in os.environ
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(
            [launcher, "run", "--offline", "--no-tray", "--adapter", "layer-shell"],
            env=dict(os.environ, WAYLAND_DEBUG="client"), stderr=log,
        )
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                assert proc.poll() is None, "installed application exited early"
                reply = subprocess.run(
                    [launcher, "status"], capture_output=True, text=True, timeout=10
                )
                if reply.returncode == 0:
                    state = json.loads(reply.stdout)
                    if state["screens"] and all(
                        screen["displayed_scene"] == "Aurora" and screen["has_quote"]
                        for screen in state["screens"].values()
                    ):
                        assert state["pid"] == proc.pid and not state["screen_errors"], state
                        break
                time.sleep(0.5)
            else:
                raise RuntimeError("no displayed scene on the headless output")
            subprocess.run([launcher, "quit"], check=True, timeout=10)
            assert proc.wait(timeout=15) == 0
            log.seek(0)
            trace = log.read()
            assert any(b".get_layer_surface(" in line and b"coinpaper-wayland" in line
                       for line in trace.splitlines()), "no wallpaper layer request"
            assert any(b"zwlr_layer_surface_v1" in line and b".ack_configure(" in line
                       for line in trace.splitlines()), "no Layer Shell configure ack"
            print("System Qt, installed launcher and Layer Shell handshake OK")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def main():
    if not __debug__:
        raise RuntimeError("CI requires assertions")
    sandbox = Path(os.environ["CI_KIT_SANDBOX"]).resolve(strict=True)
    home = sandbox / "profile"
    assert sandbox != Path("/") and Path.cwd().is_relative_to(sandbox)
    assert Path.home().resolve(strict=True) == home
    assert Path(os.environ["XDG_DATA_HOME"]).resolve() == home / "data"
    assert Path(os.environ["XDG_CONFIG_HOME"]).resolve() == home / "config"
    assert Path(os.environ["XDG_RUNTIME_DIR"]).resolve(strict=True) == home / "run"
    arch = platform.machine()
    assert arch == os.environ["ARCH"]
    system = os.environ.get("TEST_SYSTEM_SWAY") == "1"
    if system:
        assert QtCore.qVersion().startswith("6.12.") and PySide6.__version__.startswith("6.12.")
        assert "LD_LIBRARY_PATH" not in os.environ
    else:
        assert QtCore.qVersion() == PySide6.__version__ == "6.12.1"
    kit = json.loads(Path("manifest.json").read_bytes())
    assert kit["schema"] == 3
    assert set(kit["architectures"]) == {"x86_64", "aarch64"}
    selected = Path(kit["architectures"][arch]["helper"])
    other_arch, = set(kit["architectures"]) - {arch}
    other = Path(kit["architectures"][other_arch]["helper"])
    for path in (selected, other):
        assert path.resolve(strict=True).is_relative_to(Path.cwd())
        assert not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1
    data = Path(os.environ["XDG_DATA_HOME"])
    target = data / "coinpaper-wayland"
    launcher = Path.home() / ".local/bin/coinpaper-wayland"
    desktop = data / "applications/coinpaper-wayland.desktop"
    settings = Path(os.environ["XDG_CONFIG_HOME"]) / "coinpaper-wayland/settings.json"
    assert not any(os.path.lexists(p) for p in (launcher, target, desktop))
    for phase, args in (("install", []), ("update", ["--update"])):
        reject_corruption(other, args, Path.home())
        subprocess.run(["./install.sh", *args], check=True)
        manifest = target / "manifest.json"
        metadata = json.loads((target / "install.json").read_bytes())
        for record in (metadata, json.loads(manifest.read_bytes())):
            assert record["schema"] == 2 and record["arch"] == arch
        assert metadata["manifest_sha256"] == digest(manifest)
        helper = target / ".local/coinpaper-wayland" / selected.name
        assert list(helper.parent.iterdir()) == [helper]
        assert list(target.rglob("liblayershell_helper_*")) == [helper]
        assert list(target.rglob("*.so")) == [helper]
        expected = {item["path"]: item["sha256"] for item in kit["files"]}
        del expected[str(other)]
        expected[str(helper.relative_to(target))] = expected.pop(str(selected))
        files = json.loads(manifest.read_bytes())["files"]
        assert len(files) == len(expected)
        assert {item["path"]: item["sha256"] for item in files} == expected
        for path, checksum in expected.items():
            assert digest(target / path) == checksum, path
        assert digest(helper) == digest(selected)
        lib = ctypes.CDLL(str(helper), mode=os.RTLD_NOW | os.RTLD_LOCAL)
        assert lib.coinpaper_layer_shell_configure
        assert launcher.is_symlink() and launcher.resolve(strict=True) == target / launcher.name
        lines = desktop.read_text().splitlines()
        assert "Icon=coinpaper-wayland" in lines and "Type=Application" in lines
        command, = [line[5:] for line in lines if line.startswith("Exec=")]
        assert shlex.split(command) == ["/usr/bin/setsid", "--", str(launcher), "open-settings"]
        subprocess.run([launcher, "--help"], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["./install.sh", "--version"], check=True)
        if phase == "install":
            settings.parent.mkdir(parents=True, exist_ok=True)
            settings.write_bytes(b"{}\n")
        assert settings.read_bytes() == b"{}\n"
        print(arch, phase, "Qt", QtCore.qVersion(), "loaded", digest(helper), flush=True)
    if system:
        exercise_layer(launcher)
    subprocess.run(["./install.sh", "--uninstall"], check=True)
    assert not any(os.path.lexists(p) for p in (launcher, target, desktop))
    assert settings.read_bytes() == b"{}\n"
    print(arch, "uninstall OK, settings preserved")


if __name__ == "__main__":
    main()
