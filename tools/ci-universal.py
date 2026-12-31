"""Exercise the unpacked test kit on a disposable native runner."""

import ctypes
import hashlib
import json
import os
import platform
from pathlib import Path
import subprocess

import PySide6
from PySide6 import QtCore, QtGui, QtQml, QtQuick, QtWidgets  # noqa: F401


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    arch = platform.machine()
    assert arch == os.environ["ARCH"]
    assert QtCore.qVersion() == PySide6.__version__ == "6.12.1"
    kit = json.loads(Path("manifest.json").read_bytes())
    assert kit["schema"] == 3
    assert set(kit["architectures"]) == {"x86_64", "aarch64"}
    selected = Path(kit["architectures"][arch]["helper"])
    data = Path(os.environ["XDG_DATA_HOME"])
    target = data / "coinpaper-wayland"
    launcher = Path.home() / ".local/bin/coinpaper-wayland"
    desktop = data / "applications/coinpaper-wayland.desktop"
    settings = Path(os.environ["XDG_CONFIG_HOME"]) / "coinpaper-wayland/settings.json"
    assert not any(os.path.lexists(p) for p in (launcher, target, desktop))
    for phase, args in (("install", []), ("update", ["--update"])):
        subprocess.run(["./install.sh", *args], check=True)
        manifest = target / "manifest.json"
        metadata = json.loads((target / "install.json").read_bytes())
        for record in (metadata, json.loads(manifest.read_bytes())):
            assert record["schema"] == 2 and record["arch"] == arch
        assert metadata["manifest_sha256"] == digest(manifest)
        helper = target / ".local/coinpaper-wayland" / selected.name
        assert list(target.rglob("*.so")) == [helper]
        assert digest(helper) == digest(selected)
        lib = ctypes.CDLL(str(helper), mode=os.RTLD_NOW | os.RTLD_LOCAL)
        assert lib.coinpaper_layer_shell_configure
        assert launcher.is_file() and desktop.is_file()
        subprocess.run(["./install.sh", "--version"], check=True)
        if phase == "install":
            settings.parent.mkdir(parents=True, exist_ok=True)
            settings.write_bytes(b"{}\n")
        assert settings.read_bytes() == b"{}\n"
        print(arch, phase, "Qt", QtCore.qVersion(), "loaded", digest(helper), flush=True)
    subprocess.run(["./install.sh", "--uninstall"], check=True)
    assert not any(os.path.lexists(p) for p in (launcher, target, desktop))
    assert settings.read_bytes() == b"{}\n"
    print(arch, "uninstall OK, settings preserved")


if __name__ == "__main__":
    main()
